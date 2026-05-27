#!/usr/bin/env python3
"""
AgentOrg CLI — 从命令行或脚本中操作 Agent 数据总线。

用法:
  python agentorg-cli.py status
  python agentorg-cli.py register --id alpha --name "开发助手" --role dev
  python agentorg-cli.py heartbeat --id alpha --session s_123

  python agentorg-cli.py log --agent alpha --action "完成任务" --detail "写了登录页面" --session s_123
  python agentorg-cli.py memory --agent alpha --content "用户偏好: 暗色主题"
  python agentorg-cli.py task --title "修复API" --assignee d2 --priority high

  python agentorg-cli.py tasks --assignee alpha
  python agentorg-cli.py memories --agent alpha --limit 10
  python agentorg-cli.py sessions --limit 5
  python agentorg-cli.py logs --agent alpha
"""
import sys, json, urllib.request, urllib.parse

HOST = "http://127.0.0.1:18789"

def api(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(HOST+path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode("utf-8"))
    except Exception as e:
        return {"error": str(e)}

def cmd_status(args=None):
    d = api("GET", "/api/status")
    if "error" in d: print("ERROR:", d["error"]); return
    print(f"  AgentOrg {d.get('version','?')} — PID {d.get('pid','?')}")
    print(f"  Agents: {d['agents']}  |  Tasks: {d['tasks']}  |  ", end="")
    print(f"Memories: {d['memories']}  |  Logs: {d['logs']}  |  Sessions: {d['sessions']}")

def cmd_register(args):
    body = {
        "id": args.get("--id") or args.get("--agent") or "ag_unknown",
        "name": args.get("--name", "New Agent"),
        "role": args.get("--role", ""),
        "dept": args.get("--dept", "general"),
        "level": args.get("--level", "worker"),
        "status": args.get("--status", "idle"),
        "description": args.get("--desc", ""),
        "apiserver": args.get("--apiserver", ""),
        "metadata": args.get("--metadata", "{}"),
    }
    if "--session" in args: body["session_id"] = args["--session"]
    if "--source" in args: body["source"] = args["--source"]
    if "--summary" in args: body["summary"] = args["--summary"]
    if "--msg_count" in args: body["msg_count"] = int(args["--msg_count"])
    d = api("POST", "/api/agents/register", body)
    print(json.dumps(d, ensure_ascii=False, indent=2))

def cmd_log(args):
    body = {
        "agent_id": args.get("--agent") or args.get("--id", "system"),
        "action": args.get("--action", "action"),
        "detail": args.get("--detail", ""),
    }
    if "--session" in args: body["session_id"] = args["--session"]
    d = api("POST", "/api/logs", body)
    print(json.dumps(d, ensure_ascii=False, indent=2))

def cmd_memory(args):
    body = {
        "agent_id": args.get("--agent") or args.get("--id", "system"),
        "content": args.get("--content", ""),
        "category": args.get("--category", "note"),
        "importance": int(args.get("--importance", 1)),
    }
    d = api("POST", "/api/memories", body)
    print(json.dumps(d, ensure_ascii=False, indent=2))

def cmd_task(args):
    body = {
        "title": args.get("--title", "Task"),
        "description": args.get("--desc", ""),
        "assignee": args.get("--assignee", ""),
        "dept": args.get("--dept", ""),
        "priority": args.get("--priority", "medium"),
    }
    d = api("POST", "/api/tasks", body)
    print(json.dumps(d, ensure_ascii=False, indent=2))

def cmd_tasks(args):
    qs = urllib.parse.urlencode({k: v for k, v in [
        ("assignee", args.get("--assignee")),
        ("status", args.get("--status")),
        ("dept", args.get("--dept")),
    ] if v})
    d = api("GET", "/api/tasks?"+qs)
    if "error" in d: print("ERROR:", d["error"]); return
    print(f"Tasks ({len(d['tasks'])}):")
    for t in d["tasks"]:
        print(f"  [{t['status']:12}] {t['title']:30} → {t.get('an','')} (#{t['priority']})")

def cmd_memories(args):
    qs = urllib.parse.urlencode({k: v for k, v in [
        ("agent_id", args.get("--agent") or args.get("--id")),
        ("limit", args.get("--limit", "10")),
    ] if v})
    d = api("GET", "/api/memories?"+qs)
    if "error" in d: print("ERROR:", d["error"]); return
    print(f"Memories ({len(d['memories'])}):")
    for m in d["memories"]:
        print(f"  [{m['agent_id']:10}] [{m['category']:8}] {m.get('content','')[:80]}")

def cmd_sessions(args):
    qs = urllib.parse.urlencode({"limit": args.get("--limit", "10")})
    d = api("GET", "/api/sessions?"+qs)
    if "error" in d: print("ERROR:", d["error"]); return
    print(f"Sessions ({len(d['sessions'])}):")
    for s in d["sessions"]:
        print(f"  [{s.get('an',s['agent_id']):10}] {s['source']:12} | {s.get('summary','')[:50]} | msgs:{s['msg_count']}")

def cmd_logs(args):
    qs = urllib.parse.urlencode({k: v for k, v in [
        ("agent_id", args.get("--agent") or args.get("--id")),
        ("limit", args.get("--limit", "20")),
    ] if v})
    d = api("GET", "/api/logs?"+qs)
    if "error" in d: print("ERROR:", d["error"]); return
    print(f"Logs ({len(d['logs'])}):")
    for l in d["logs"]:
        print(f"  [{l.get('an','?'):10}] {l['action']:20} {l.get('detail','')[:60]}")

def cmd_agents(args):
    d = api("GET", "/api/agents")
    if "error" in d: print("ERROR:", d["error"]); return
    print(f"Agents ({len(d['agents'])}):")
    for a in d["agents"]:
        hb = ""
        if a.get("heartbeat_at"): hb = f" HB:{a['heartbeat_at'][:19]}"
        print(f"  [{a['level']:6}] {a['id']:12} {a['name']:20} {a['role']:15} {a['dept']:12} {a['status']:8}{hb}")

def cmd_help():
    print(__doc__)

CMDS = {
    "status": cmd_status, "register": cmd_register, "log": cmd_log,
    "memory": cmd_memory, "task": cmd_task, "tasks": cmd_tasks,
    "memories": cmd_memories, "sessions": cmd_sessions, "logs": cmd_logs,
    "agents": cmd_agents, "help": cmd_help,
}

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        cmd_help(); sys.exit(0)
    cmd = args[0]
    if cmd not in CMDS:
        print(f"Unknown command: {cmd}"); print("Commands:", ", ".join(CMDS.keys())); sys.exit(1)
    # 解析 key=value 参数
    kwargs = {}
    i = 1
    while i < len(args):
        if args[i].startswith("--"):
            if i+1 < len(args) and not args[i+1].startswith("--"):
                kwargs[args[i]] = args[i+1]; i += 2
            else:
                kwargs[args[i]] = True; i += 1
        else: i += 1
    CMDS[cmd](kwargs)
