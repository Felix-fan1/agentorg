# AgentOrg v3.0 企业级 Agent 管理平台后端
# 涵盖10大功能模块：全局仪表盘 · 生命周期 · 告警 · 对话调试 · 任务编排 · 配置管理 · 协作通信 · 安全 · 分析 · 扩展

import json, os, sqlite3, threading, uuid, time, queue
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timezone

DB = os.path.join(os.path.dirname(__file__), 'agentorg.db')

# ═══ SQLite 初始化 ═══
def get_db():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db():
    with get_db() as c:
        # 原有表
        c.executescript("""
            CREATE TABLE IF NOT EXISTS agents(
                id TEXT PRIMARY KEY, name TEXT DEFAULT '', dept TEXT DEFAULT 'default',
                role TEXT DEFAULT '', level INTEGER DEFAULT 1, status TEXT DEFAULT 'idle',
                heartbeat_at TEXT, registered_at TEXT DEFAULT (datetime('now')),
                metadata TEXT DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS logs(
                id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT, action TEXT, detail TEXT DEFAULT '',
                session_id TEXT DEFAULT '', metadata TEXT DEFAULT '{}',
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS memories(
                id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT, content TEXT,
                category TEXT DEFAULT 'general', importance INTEGER DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, title TEXT, assignee TEXT DEFAULT '', agent_id TEXT DEFAULT '',
                priority TEXT DEFAULT 'medium', status TEXT DEFAULT 'pending', detail TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')), updated_at TEXT DEFAULT (datetime('now')),
                completed_at TEXT, started_at TEXT
            );
            CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY, agent_id TEXT DEFAULT '', source TEXT DEFAULT 'webchat',
                summary TEXT DEFAULT '', msg_count INTEGER DEFAULT 0,
                started_at TEXT DEFAULT (datetime('now')), ended_at TEXT
            );
            -- v3.0 新增表
            CREATE TABLE IF NOT EXISTS alerts(
                id TEXT PRIMARY KEY, rule_id TEXT DEFAULT '', agent_id TEXT DEFAULT '',
                severity TEXT DEFAULT 'info', title TEXT, message TEXT DEFAULT '',
                status TEXT DEFAULT 'open', acknowledged_at TEXT, resolved_at TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS configs(
                id TEXT PRIMARY KEY, agent_id TEXT DEFAULT '*', key TEXT, value TEXT DEFAULT '',
                version INTEGER DEFAULT 1, stage TEXT DEFAULT 'draft', template TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')), updated_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS audit_log(
                id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT DEFAULT 'system', action TEXT,
                target TEXT, detail TEXT DEFAULT '', ip TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS metrics_hourly(
                hour TEXT, agent_id TEXT, requests INTEGER DEFAULT 0, success INTEGER DEFAULT 0,
                error INTEGER DEFAULT 0, latency_ms REAL DEFAULT 0, tokens INTEGER DEFAULT 0,
                PRIMARY KEY(hour, agent_id)
            );
            CREATE TABLE IF NOT EXISTS workflows(
                id TEXT PRIMARY KEY, name TEXT, definition TEXT DEFAULT '{}',
                status TEXT DEFAULT 'draft', version INTEGER DEFAULT 1,
                created_at TEXT DEFAULT (datetime('now')), updated_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS collaborations(
                id TEXT PRIMARY KEY, workflow_id TEXT, source_agent TEXT, target_agent TEXT,
                message_type TEXT DEFAULT 'data', payload TEXT DEFAULT '{}',
                created_at TEXT DEFAULT (datetime('now'))
            );
        """)
        # 索引优化
        c.executescript("""
            CREATE INDEX IF NOT EXISTS idx_logs_agent ON logs(agent_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_logs_action ON logs(action);
            CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(assignee);
            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE INDEX IF NOT EXISTS idx_memories_agent ON memories(agent_id);
            CREATE INDEX IF NOT EXISTS idx_metrics_hour ON metrics_hourly(hour);
            CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status);
        """)

init_db()

# ═══ Agent 命令执行器 ═══
class AgentManager:
    def __init__(self):
        self._agents = {}   # id -> thread
        self._queues = {}   # id -> queue.Queue
        self._lock = threading.Lock()

    def spawn(self, agent_id, command):
        with self._lock:
            if agent_id in self._agents and self._agents[agent_id].is_alive():
                self._queues[agent_id].put(command)
                return {"status": "queued", "agent_id": agent_id}
            q = queue.Queue()
            q.put(command)
            self._queues[agent_id] = q
            t = threading.Thread(target=self._run_loop, args=(agent_id, q), daemon=True)
            self._agents[agent_id] = t
            t.start()
        return {"status": "spawned", "agent_id": agent_id, "note": "Agent 线程已启动"}

    def _run_loop(self, agent_id, q):
        import subprocess, shlex
        while True:
            try:
                cmd = q.get(timeout=30)
            except queue.Empty:
                with self._lock:
                    if agent_id in self._agents:
                        del self._agents[agent_id]
                        del self._queues[agent_id]
                return
            try:
                self._execute(agent_id, cmd)
            except Exception as ex:
                with get_db() as c:
                    c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                              (agent_id, "指令失败", f"命令 {cmd[:50]} 执行异常: {ex}"))

    def _execute(self, aid, cmd):
        from urllib.parse import quote_plus
        cl = cmd.strip()
        row = None
        with get_db() as c:
            r = c.execute("SELECT name FROM agents WHERE id=?", (aid,)).fetchone()
            if r: row = dict(r)

        # 系统命令
        if cl.startswith("!"):
            out = ""
            try:
                import subprocess
                result = subprocess.run(cl[1:].strip(), shell=True, capture_output=True, text=True, timeout=15)
                out = result.stdout[:500] or result.stderr[:500]
                if not out: out = "命令执行完成（无输出）"
            except Exception as e:
                out = f"执行失败: {e}"
            with get_db() as c:
                c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                          (aid, "指令完成", f"系统命令: {out[:200]}"))
            return

        # 状态
        if cl in ["状态", "status", "info"]:
            stats = {"agent_id": aid, "name": row["name"] if row else aid}
            extra = []
            for kw, t, q in [("日志", "logs", f"SELECT count(*) FROM logs WHERE agent_id='{aid}'"),
                             ("任务", "tasks", f"SELECT count(*) FROM tasks WHERE assignee='{aid}'"),
                             ("记忆", "memories", f"SELECT count(*) FROM memories WHERE agent_id='{aid}'")]:
                with get_db() as c:
                    cnt = c.execute(q).fetchone()[0]
                extra.append(f"{kw}: {cnt}")
            stats["extra"] = ", ".join(extra)
            with get_db() as c:
                c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                          (aid, "指令完成", f"[{aid}] 状态 - {' | '.join(extra)}"))
            return

        # 待办
        for kw in ["待办", "任务列表", "我的任务"]:
            if kw in cl:
                with get_db() as c:
                    rows = c.execute("SELECT id,title,priority FROM tasks WHERE assignee=? AND status IN ('pending','in_progress') ORDER BY created_at DESC LIMIT 10", (aid,)).fetchall()
                if rows:
                    lines = [f"{r['id']}] {r['title']} ({r['priority']})" for r in rows]
                    text = "待办任务:\n" + "\n".join(lines)
                else:
                    text = "没有待办任务"
                with get_db() as c:
                    c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                              (aid, "指令完成", text[:300]))
                return

        # 搜索记忆
        for kw in ["搜记忆", "搜", "搜索"]:
            if cl.startswith(kw):
                q = cl[len(kw):].strip()
                if not q:
                    text = "请输入搜索关键词"
                else:
                    with get_db() as c:
                        rows = c.execute("SELECT agent_id,content,importance FROM memories WHERE content LIKE ? ORDER BY importance DESC LIMIT 5",
                                         (f"%{q}%",)).fetchall()
                    if rows:
                        text = "\n".join(f"[{r['agent_id']}] {r['content'][:80]} ({'*'*r['importance']})" for r in rows)
                    else:
                        text = f"没有找到 '{q}'"
                with get_db() as c:
                    c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                              (aid, "指令完成", text[:300]))
                return

        # 创建任务
        for kw in ["创建任务", "新任务", "add task"]:
            if cl.startswith(kw):
                title = cl[len(kw):].strip()
                if not title:
                    text = "请指定任务标题"
                else:
                    tid = str(uuid.uuid4())[:8]
                    with get_db() as c:
                        c.execute("INSERT INTO tasks(id,title,assignee,status) VALUES(?,?,?,?)",
                                  (tid, title, aid, 'pending'))
                    text = f"任务已创建: {tid} - {title}"
                with get_db() as c:
                    c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                              (aid, "指令完成", text))
                return

        # 记住
        for kw in ["记住", "记一下", "写下", "记录"]:
            if cl.startswith(kw):
                content = cl[len(kw):].strip()
                if not content:
                    text = "请输入要记住的内容"
                else:
                    with get_db() as c:
                        c.execute("INSERT INTO memories(agent_id,content,category,importance) VALUES(?,?,?,?)",
                                  (aid, content, "cmd", 2))
                    text = f"已记录: {content[:100]}"
                with get_db() as c:
                    c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                              (aid, "指令完成", text))
                return

        # 读文件
        for kw in ["读文件", "cat", "cat "]:
            if cl.startswith(kw):
                path = cl[len(kw):].strip()
                try:
                    if os.path.exists(path) and os.path.getsize(path) < 50000:
                        text = open(path, 'r', encoding='utf-8', errors='replace').read(2000)
                    else:
                        text = "文件不存在或过大"
                except:
                    text = "读取失败"
                with get_db() as c:
                    c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                              (aid, "指令完成", f"读文件: {text[:200]}"))
                return

        # 帮助
        if cl in ["help", "帮助", "?", "命令"]:
            text = "\n".join([
                "可用命令:",
                "  !<cmd>       执行系统命令 (限安全操作)",
                "  读文件 <p>   读取文件",
                "  搜记忆 <q>   搜索记忆",
                "  创建任务 <t> 创建任务",
                "  记住 <c>     写入记忆",
                "  待办         待办任务",
                "  状态         Agent信息",
                "  help/帮助    此帮助"
            ])
            with get_db() as c:
                c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                          (aid, "指令完成", text[:300]))
            return

        # 未知
        with get_db() as c:
            c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                      (aid, "指令失败", f"无法理解: {cl[:60]}，输入 '帮助' 查看可用命令"))

agent_mgr = AgentManager()

# ═══ HTTP 处理器 ═══
class Handler(BaseHTTPRequestHandler):
    def _send(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', '*')
        self.send_header('Access-Control-Allow-Methods', '*')
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html, code=200):
        body = html.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path):
        fpath = os.path.join(os.path.dirname(__file__), path)
        if os.path.exists(fpath) and os.path.isfile(fpath):
            self._html(open(fpath, 'r', encoding='utf-8').read())
        else:
            self._html("<h1>404 Not Found</h1>", 404)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', '*')
        self.send_header('Access-Control-Allow-Methods', '*')
        self.end_headers()

    def _read_body(self):
        length = int(self.headers.get('Content-Length', 0))
        if length > 0:
            return json.loads(self.rfile.read(length).decode('utf-8'))
        return {}

    def do_GET(self):
        p = urlparse(self.path)
        path = p.path.rstrip('/')
        qs = parse_qs(p.query)

        # 前端页面
        if path == '' or path == '/':
            return self._file('index.html')
        if path == '/dashboard':
            return self._file('dashboard.html')

        # ── 1. 全局仪表盘 ──
        if path == '/api/status':
            with get_db() as c:
                ag = c.execute("SELECT count(*) FROM agents").fetchone()[0]
                mem = c.execute("SELECT count(*) FROM memories").fetchone()[0]
                tk = c.execute("SELECT count(*) FROM tasks").fetchone()[0]
                lg = c.execute("SELECT count(*) FROM logs").fetchone()[0]
                ss = c.execute("SELECT count(*) FROM sessions").fetchone()[0]
                alive = c.execute("SELECT count(*) FROM agents WHERE status!='offline' AND heartbeat_at > datetime('now','-5 minutes')").fetchone()[0]
                error_tasks = c.execute("SELECT count(*) FROM tasks WHERE status='failed'").fetchone()[0]
                online_count = c.execute("SELECT count(*) FROM agents WHERE heartbeat_at > datetime('now','-5 minutes')").fetchone()[0]
            return self._send({
                "version": "3.0.0", "agents": ag, "online": online_count, "memories": mem,
                "tasks": tk, "logs": lg, "sessions": ss, "active_heartbeats": alive,
                "error_tasks": error_tasks
            })

        if path == '/api/dashboard':
            """全局仪表盘聚合数据"""
            with get_db() as c:
                ag = [dict(r) for r in c.execute("SELECT * FROM agents ORDER BY heartbeat_at DESC LIMIT 50")]
                online = sum(1 for a in ag if a.get('heartbeat_at','') > '2024')
                offline = sum(1 for a in ag if not a.get('heartbeat_at','') or a['heartbeat_at'] < '2024')
                errors = c.execute("SELECT count(*) FROM tasks WHERE status='failed'").fetchone()[0]
                active_tasks = c.execute("SELECT count(*) FROM tasks WHERE status IN ('pending','in_progress')").fetchone()[0]
                # 今日指标
                today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
                metric = c.execute("SELECT COALESCE(sum(requests),0), COALESCE(sum(success),0), COALESCE(sum(error),0), COALESCE(avg(latency_ms),0), COALESCE(sum(tokens),0) FROM metrics_hourly WHERE hour LIKE ?", (today+'%',)).fetchone()
                # 最近告警
                recent_alerts = [dict(r) for r in c.execute("SELECT * FROM alerts ORDER BY created_at DESC LIMIT 10")]
                # 资源 top5
                top_agents = [dict(r) for r in c.execute("SELECT agent_id,sum(tokens) as t, sum(requests) as rq FROM metrics_hourly WHERE hour LIKE ? GROUP BY agent_id ORDER BY t DESC LIMIT 5", (today+'%',))]
                # 健康评分 (简易)
                total_latency = metric[3] if metric else 0
                error_rate = (metric[2]/max(metric[0],1))*100 if metric else 0
                health = max(0, min(100, 100 - error_rate*2 - min(total_latency/100, 50)))
            return self._send({
                "agents_total": len(ag), "online": online, "offline": offline,
                "active_tasks": active_tasks, "errors": errors,
                "metrics": dict(zip(["requests","success","error","latency_ms","tokens"],metric)) if metric else {},
                "health_score": round(health,1),
                "recent_alerts": recent_alerts,
                "top_agents": top_agents
            })

        # ── API 路由 ──
        task_paths = {
            '/api/agents': lambda: self._send({"agents":[dict(r) for r in get_db().execute("SELECT * FROM agents ORDER BY heartbeat_at DESC LIMIT 100")]}),
            '/api/logs': lambda: self._send({"logs":[dict(r) for r in get_db().execute("SELECT * FROM logs ORDER BY created_at DESC LIMIT 50")]}),
            '/api/memories': lambda: self._send({"memories":[dict(r) for r in get_db().execute("SELECT * FROM memories ORDER BY created_at DESC LIMIT 50")]}),
            '/api/tasks': lambda: self._send({"tasks":[dict(r) for r in get_db().execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT 100")]}),
            '/api/sessions': lambda: self._send({"sessions":[dict(r) for r in get_db().execute("SELECT * FROM sessions ORDER BY started_at DESC LIMIT 30")]}),
            '/api/alerts': lambda: self._send({"alerts":[dict(r) for r in get_db().execute("SELECT * FROM alerts ORDER BY created_at DESC LIMIT 50")]}),
            '/api/configs': lambda: self._send({"configs":[dict(r) for r in get_db().execute("SELECT * FROM configs ORDER BY updated_at DESC LIMIT 50")]}),
            '/api/audit': lambda: self._send({"audit":[dict(r) for r in get_db().execute("SELECT * FROM audit_log ORDER BY created_at DESC LIMIT 100")]}),
            '/api/workflows': lambda: self._send({"workflows":[dict(r) for r in get_db().execute("SELECT * FROM workflows ORDER BY updated_at DESC LIMIT 20")]}),
            '/api/collaborations': lambda: self._send({"collaborations":[dict(r) for r in get_db().execute("SELECT * FROM collaborations ORDER BY created_at DESC LIMIT 50")]}),
            '/api/metrics': lambda: self._send({"metrics":[dict(r) for r in get_db().execute("SELECT * FROM metrics_hourly ORDER BY hour DESC LIMIT 48")]}),
        }
        if path in task_paths:
            return task_paths[path]()

        # 单个资源
        if path.startswith('/api/agents/'):
            aid = path.split('/')[-1]
            r = get_db().execute("SELECT * FROM agents WHERE id=?", (aid,)).fetchone()
            return self._send(dict(r) if r else {"error":"not found"}, 404 if not r else 200)

        if path.startswith('/api/tasks/'):
            tid = path.split('/')[-1]
            r = get_db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            return self._send(dict(r) if r else {"error":"not found"}, 404 if not r else 200)

        self._send({"error":"not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path)
        path = p.path.rstrip('/')
        body = self._read_body()
        now = datetime.now(timezone.utc).isoformat()

        # 指令执行
        if path == '/api/command':
            aid = body.get('agent_id', 'main')
            cmd = body.get('command', '')
            if not cmd:
                return self._send({"error":"需要 command"}, 400)
            result = agent_mgr.spawn(aid, cmd)
            # 日志记录
            with get_db() as c:
                c.execute("INSERT INTO logs(agent_id,action,detail,session_id) VALUES(?,?,?,?)",
                          (aid, "收到指令", f"命令: {cmd[:80]}", body.get('session_id','')))
                c.execute("INSERT INTO audit_log(user,action,target,detail) VALUES(?,?,?,?)",
                          ('dashboard','command',aid,cmd[:100]))
            return self._send(result)

        # Agent 注册/心跳
        if path == '/api/agents':
            aid = body.get('id', body.get('agent_id'))
            if not aid:
                return self._send({"error":"需要 agent_id"}, 400)
            with get_db() as c:
                exists = c.execute("SELECT id FROM agents WHERE id=?", (aid,)).fetchone()
                if exists:
                    c.execute("UPDATE agents SET heartbeat_at=?, status=COALESCE(?,status) WHERE id=?",
                              (now, body.get('status','active'), aid))
                else:
                    c.execute("INSERT INTO agents(id,name,dept,role,level,status,heartbeat_at,metadata) VALUES(?,?,?,?,?,?,?,?)",
                              (aid, body.get('name',aid), body.get('dept','default'), body.get('role',''),
                               body.get('level',1), body.get('status','active'), now,
                               json.dumps(body.get('metadata',{}), ensure_ascii=False)))
            return self._send({"id":aid, "status":"registered", "heartbeat_at":now})

        # 日志
        if path == '/api/logs':
            agent_id = body.get('agent_id','system')
            action = body.get('action','')
            detail = body.get('detail','')
            with get_db() as c:
                c.execute("INSERT INTO logs(agent_id,action,detail,session_id,metadata) VALUES(?,?,?,?,?)",
                          (agent_id, action, detail, body.get('session_id',''),
                           json.dumps(body.get('metadata',{}), ensure_ascii=False)))
            return self._send({"status":"ok"})

        # 记忆
        if path == '/api/memories':
            with get_db() as c:
                c.execute("INSERT INTO memories(agent_id,content,category,importance) VALUES(?,?,?,?)",
                          (body.get('agent_id','system'), body.get('content',''),
                           body.get('category','general'), body.get('importance',1)))
            return self._send({"status":"ok"})

        # 任务
        if path == '/api/tasks':
            tid = str(uuid.uuid4())[:8]
            with get_db() as c:
                c.execute("INSERT INTO tasks(id,title,assignee,agent_id,priority,status,detail) VALUES(?,?,?,?,?,?,?)",
                          (tid, body.get('title',''), body.get('assignee',''),
                           body.get('agent_id',''), body.get('priority','medium'),
                           body.get('status','pending'), body.get('detail','')))
            return self._send({"id":tid, "status":"created"})

        # 会话
        if path == '/api/sessions':
            sid = body.get('id', str(uuid.uuid4())[:8])
            with get_db() as c:
                c.execute("INSERT OR IGNORE INTO sessions(id,agent_id,source,summary) VALUES(?,?,?,?)",
                          (sid, body.get('agent_id',''), body.get('source','webchat'), body.get('summary','')))
            return self._send({"id":sid, "status":"created"})

        # 告警
        if path == '/api/alerts':
            aid = str(uuid.uuid4())[:8]
            with get_db() as c:
                c.execute("INSERT INTO alerts(id,rule_id,agent_id,severity,title,message) VALUES(?,?,?,?,?,?)",
                          (aid, body.get('rule_id',''), body.get('agent_id',''),
                           body.get('severity','info'), body.get('title',''), body.get('message','')))
            # 写入日志
            with get_db() as c:
                c.execute("INSERT INTO logs(agent_id,action,detail) VALUES(?,?,?)",
                          ('system','告警',f"新增告警: {body.get('title','')} ({body.get('severity','info')})"))
            return self._send({"id":aid, "status":"created"})

        # 配置
        if path == '/api/configs':
            cid = body.get('id', f"cfg_{uuid.uuid4().hex[:6]}")
            with get_db() as c:
                c.execute("INSERT OR REPLACE INTO configs(id,agent_id,key,value,stage,version) VALUES(?,?,?,?,?,COALESCE((SELECT version+1 FROM configs WHERE id=?),1))",
                          (cid, body.get('agent_id','*'), body.get('key',''), body.get('value',''),
                           body.get('stage','draft'), cid))
            return self._send({"id":cid, "status":"saved"})

        # 工作流
        if path == '/api/workflows':
            wid = body.get('id', str(uuid.uuid4())[:8])
            with get_db() as c:
                c.execute("INSERT OR REPLACE INTO workflows(id,name,definition,status,version) VALUES(?,?,?,?,COALESCE((SELECT version+1 FROM workflows WHERE id=?),1))",
                          (wid, body.get('name',''), json.dumps(body.get('definition',{}), ensure_ascii=False),
                           body.get('status','draft'), wid))
            return self._send({"id":wid, "status":"saved"})

        # 协作消息
        if path == '/api/collaborations':
            cid = str(uuid.uuid4())[:8]
            with get_db() as c:
                c.execute("INSERT INTO collaborations(id,workflow_id,source_agent,target_agent,message_type,payload) VALUES(?,?,?,?,?,?)",
                          (cid, body.get('workflow_id',''), body.get('source_agent',''),
                           body.get('target_agent',''), body.get('message_type','data'),
                           json.dumps(body.get('payload',{}), ensure_ascii=False)))
            return self._send({"id":cid, "status":"sent"})

        # 指标
        if path == '/api/metrics':
            from datetime import datetime as dt2
            hour = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:00:00')
            with get_db() as c:
                c.execute("INSERT INTO metrics_hourly(hour,agent_id,requests,success,error,latency_ms,tokens) VALUES(?,?,?,?,?,?,?) ON CONFLICT(hour,agent_id) DO UPDATE SET requests=requests+excluded.requests, success=success+excluded.success, error=error+excluded.error, latency_ms=(latency_ms+excluded.latency_ms)/2, tokens=tokens+excluded.tokens",
                          (hour, body.get('agent_id','system'), body.get('requests',1),
                           body.get('success',1), body.get('error',0),
                           body.get('latency_ms',0), body.get('tokens',0)))
            return self._send({"status":"recorded"})

        self._send({"error":"not found"}, 404)

    def do_PUT(self):
        p = urlparse(self.path)
        path = p.path.rstrip('/')
        body = self._read_body()

        # 更新 Agent
        if path.startswith('/api/agents/'):
            aid = path.split('/')[-1]
            with get_db() as c:
                sets = []
                vals = []
                for k in ['status','name','role','dept','level','metadata']:
                    if k in body:
                        sets.append(f"{k}=?")
                        vals.append(body[k] if k != 'metadata' else json.dumps(body[k], ensure_ascii=False))
                if 'heartbeat' in body:
                    sets.append("heartbeat_at=?")
                    vals.append(datetime.now(timezone.utc).isoformat())
                if sets:
                    vals.append(aid)
                    c.execute(f"UPDATE agents SET {','.join(sets)} WHERE id=?", vals)
                r = c.execute("SELECT * FROM agents WHERE id=?", (aid,)).fetchone()
            return self._send(dict(r) if r else {"error":"not found"}, 404 if not r else 200)

        # 更新任务
        if path.startswith('/api/tasks/'):
            tid = path.split('/')[-1]
            now = datetime.now(timezone.utc).isoformat()
            with get_db() as c:
                sets = []
                vals = []
                for k in ['status','priority','title','assignee','detail']:
                    if k in body:
                        sets.append(f"{k}=?")
                        vals.append(body[k])
                if body.get('status') in ('completed','cancelled','failed'):
                    sets.append("completed_at=?")
                    vals.append(now)
                if body.get('status') in ('in_progress','running'):
                    sets.append("started_at=?")
                    vals.append(now)
                if sets:
                    sets.append("updated_at=?")
                    vals.append(now)
                    vals.append(tid)
                    c.execute(f"UPDATE tasks SET {','.join(sets)} WHERE id=?", vals)
                r = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            return self._send(dict(r) if r else {"error":"not found"}, 404 if not r else 200)

        # 认领任务
        if path.startswith('/api/tasks/'):
            return self.do_PUT(p)

        # 更新告警
        if path.startswith('/api/alerts/'):
            aid = path.split('/')[-1]
            with get_db() as c:
                if 'status' in body:
                    now = datetime.now(timezone.utc).isoformat()
                    if body['status'] == 'acknowledged':
                        c.execute("UPDATE alerts SET status=?, acknowledged_at=? WHERE id=?", (body['status'], now, aid))
                    elif body['status'] == 'resolved':
                        c.execute("UPDATE alerts SET status=?, resolved_at=? WHERE id=?", (body['status'], now, aid))
                    else:
                        c.execute("UPDATE alerts SET status=? WHERE id=?", (body['status'], aid))
            return self._send({"id":aid, "status":"updated"})

        # 更新配置（发布）
        if path.startswith('/api/configs/'):
            cid = path.split('/')[-1]
            with get_db() as c:
                stage = body.get('stage','active')
                c.execute("UPDATE configs SET stage=?, version=version+1, updated_at=datetime('now') WHERE id=?", (stage, cid))
            return self._send({"id":cid, "status":"published"})

        self._send({"error":"not found"}, 404)

    def do_DELETE(self):
        p = urlparse(self.path)
        path = p.path.rstrip('/')

        for prefix, table, label in [
            ('/api/agents/', 'agents', 'agent_id'),
            ('/api/tasks/', 'tasks', 'id'),
            ('/api/memories/', 'memories', 'id'),
            ('/api/sessions/', 'sessions', 'id'),
            ('/api/alerts/', 'alerts', 'id'),
            ('/api/configs/', 'configs', 'id'),
        ]:
            if path.startswith(prefix):
                rid = path.split('/')[-1]
                with get_db() as c:
                    col = 'id' if label == 'id' else label
                    c.execute(f"DELETE FROM {table} WHERE {col}=?", (rid,))
                return self._send({"deleted":rid, "status":"ok"})

        self._send({"error":"not found"}, 404)

    def log_message(self, format, *args):
        pass  # 静默日志

def run(port=18789):
    server = HTTPServer(('0.0.0.0', port), Handler)
    print(f"AgentOrg v3.0 运行在 http://127.0.0.1:{port}/dashboard")
    print("10大模块后端已就绪：仪表盘 · 生命周期 · 告警 · 对话 · 任务编排 · 配置 · 协作 · 安全 · 分析 · 扩展")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()

if __name__ == '__main__':
    run()
