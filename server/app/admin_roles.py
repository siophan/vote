from typing import Literal

Role = Literal["admin", "editor", "reviewer", "commerce", "service", "members", "support"]
ROLE_TABS = {
    "admin": ["overview","events","submissions","works","rankings","awards","eventstats","orders","selections","products","opc","services","diet","retreat","bookings","support","content","help","users","risk","rules","accounts","audit"],
    "editor": ["events","content","works","rankings","awards","eventstats"],
    "reviewer": ["submissions","rankings","risk","eventstats"],
    "commerce": ["orders","products","selections","opc"],
    "service": ["services","diet","retreat","bookings"],
    "members": ["users","risk","rules"],
    "support": ["support","help"],
}
RESOURCES = {
    "work-desk":"rankings", "works":"works", "awards":"awards", "event-stats":"eventstats",
    "programme":"events", "submissions":"submissions", "rankings":"rankings",
    "risk":"risk", "likes":"risk", "invitations":"risk", "users":"users", "flower-rules":"rules",
    "products":"products", "orders":"orders", "settings":"products", "express-companies":"orders",
    "opc":"opc",
    "services":"services", "service-options":"services", "support":"support", "selections":"selections",
}

def permitted(role, path, params):
    if role == "admin" or path in ("me","me/password"):
        return True
    resource = path.split("/",1)[0]
    tab = RESOURCES.get(resource)
    if resource == "media":
        tab = params.get("scope")
        if tab == "submissions" and role == "editor":
            return True
    if resource == "content":
        tab = {"guide":"events","storefront":"products","distribution":"opc","levels":"rules","brand":"content","posters":"content","showcase":"events"}.get(params.get("name"),"help")
    if resource == "submissions" and path.endswith("/likes"):
        return bool({"submissions","risk"} & set(ROLE_TABS.get(role, [])))
    return tab in ROLE_TABS.get(role, [])
