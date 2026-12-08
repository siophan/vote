from typing import Literal

Role = Literal["admin", "editor", "reviewer", "commerce", "service", "members", "support"]
ROLE_TABS = {
    "admin": ["overview","events","submissions","rankings","orders","selections","products","services","support","content","help","users","risk","rules","accounts","audit"],
    "editor": ["events","content","rankings"],
    "reviewer": ["submissions","rankings","risk"],
    "commerce": ["orders","products","selections"],
    "service": ["services"],
    "members": ["users","risk","rules"],
    "support": ["support","help"],
}
RESOURCES = {
    "programme":"events", "submissions":"submissions", "rankings":"rankings",
    "risk":"risk", "likes":"risk", "invitations":"risk", "users":"users", "flower-rules":"rules",
    "products":"products", "orders":"orders", "settings":"products", "express-companies":"orders",
    "services":"services", "service-options":"services", "support":"support", "selections":"selections",
}

def permitted(role, path, params):
    if role == "admin" or path in ("me","me/password"):
        return True
    resource = path.split("/",1)[0]
    tab = RESOURCES.get(resource)
    if resource == "media":
        tab = params.get("scope")
    if resource == "content":
        tab = {"levels":"rules","brand":"content"}.get(params.get("name"),"help")
    if resource == "submissions" and path.endswith("/likes"):
        return bool({"submissions","risk"} & set(ROLE_TABS.get(role, [])))
    return tab in ROLE_TABS.get(role, [])
