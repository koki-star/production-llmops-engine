from datetime import datetime, timezone

# Made-up runbooks for a demo company. Not real company data.
RUNBOOKS = {
    "staging_access": {
        "keywords": ["staging", "kubernetes", "k8s", "cluster"],
        "text": "Open a ticket in the Access Portal and pick 'Staging cluster access'. "
                "Your team lead approves it. Access is ready in about 1 business day.",
    },
    "password_reset": {
        "keywords": ["password", "login", "reset"],
        "text": "Go to the Self-Service page and click 'Forgot password'. "
                "A reset link is sent to your work email. The link works for 15 minutes.",
    },
    "vpn": {
        "keywords": ["vpn", "remote", "home"],
        "text": "Install the company VPN app from the Software Center and sign in with your work account.",
    },
    "on_call": {
        "keywords": ["on-call", "oncall", "pager", "incident"],
        "text": "The on-call schedule is in the Ops Calendar. Swap shifts with the 'Request swap' button.",
    },
}


def search_runbook(question: str) -> dict:
    words = question.lower()
    best, best_score = None, 0
    for topic, doc in RUNBOOKS.items():
        score = sum(1 for k in doc["keywords"] if k in words)
        if score > best_score:
            best, best_score = topic, score
    if best is None:
        return {"topic": "none", "text": "No runbook found for this question."}
    return {"topic": best, "text": RUNBOOKS[best]["text"]}


def get_server_time() -> dict:
    return {"topic": "server_time", "text": "Server time (UTC) is " + datetime.now(timezone.utc).strftime("%H:%M:%S")}
