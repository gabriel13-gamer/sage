"""TEST DOUBLE ONLY. A tiny OpenAI-compatible server used by the automated tests to exercise Sage's provider plumbing
(streaming, retries, errors, JSON-protocol agent loop). It is NOT an AI model and is never started by the app.
Behaviour is deterministic and scripted; Sage's UI would label it by its real provider name 'mock'."""
import json, sys, re, time
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, JSONResponse
import uvicorn
app = FastAPI(); STATE = {"fail_once": 0, "calls": 0, "seen": []}
@app.get("/v1/models")
def models(): return {"data": [{"id": "mock-echo"}, {"id": "mock-agent"}]}
@app.post("/_fail")
def fail(): STATE["fail_once"] = 1; return {"ok": True}
@app.get("/_seen")
def seen(): return STATE["seen"]
def script(model, msgs):
    last = msgs[-1]["content"] if isinstance(msgs[-1]["content"], str) else "image"
    sysm = msgs[0]["content"] if msgs[0]["role"] == "system" else ""
    if model == "mock-agent":
        if "Return ONLY JSON: {\"steps\"" in last: return json.dumps({"steps": [{"id": 1, "title": "Write hello file", "role": "coder", "tools": ["file_write"], "depends_on": []}, {"id": 2, "title": "Compute 6*7", "role": "analyst", "tools": ["calculator"], "depends_on": []}]})
        if "Write the final report" in last: return "Report: files and calculation handled as per the verified ledger."
        if "Write hello file" in sysm:
            n = sum(1 for m in msgs if m["role"] == "assistant")
            if n == 0: return json.dumps({"thought": "write", "tool": "file_write", "args": {"path": "hello.txt", "content": "hi"}})
            return json.dumps({"step_done": True, "summary": "wrote hello.txt" if "ok\": true" in last else "write failed/denied"})
        if "Compute 6*7" in sysm:
            n = sum(1 for m in msgs if m["role"] == "assistant")
            if n == 0: return json.dumps({"tool": "calculator", "args": {"expression": "6*7"}})
            return json.dumps({"step_done": True, "summary": "42"})
    if "propose durable memories" in last: return json.dumps({"proposals": [{"content": "User prefers metric units", "kind": "preference", "confidence": "stated", "updates": None}]})
    if "search queries" in last: return json.dumps({"queries": ["python release schedule"]})
    if "remain unanswered" in last: return "none"
    if "Sources (only these" in sysm: 
        return "According to the first source [1], the answer is documented. A bogus cite [99]."
    docs = re.findall(r"Document: (.*?) \(id", sysm)
    return "ECHO(" + model + "): " + last[:200] + (" | DOCS:" + ",".join(docs) if docs else "") + (" | MEM" if "metric" in sysm else "")
@app.post("/v1/chat/completions")
async def chat(req: Request):
    b = await req.json(); STATE["seen"].append(b)
    if STATE["fail_once"]: STATE["fail_once"] = 0; return JSONResponse({"error": "overloaded"}, status_code=503)
    text = script(b["model"], b["messages"])
    async def gen():
        for i in range(0, len(text), 7):
            yield "data: " + json.dumps({"choices": [{"delta": {"content": text[i:i+7]}}]}) + "\n\n"; 
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
if __name__ == "__main__": uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 9911, log_level="warning")
