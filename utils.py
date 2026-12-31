import hashlib
from functools import wraps
from flask import (session, redirect, url_for, request,
                   jsonify, render_template)
from db import get_db


# ============================================================
# 密码 / 登录
# ============================================================
def hash_password(pwd: str) -> str:
    return hashlib.sha256(pwd.encode("utf-8")).hexdigest()


def verify_password(pwd: str, hashed: str) -> bool:
    return hash_password(pwd) == hashed


def current_user():
    return session.get("user")


def login_required(role=None):
    """
    role 可选值：
      - None       : 只要登录即可
      - "admin"    : 必须是 admin 或 admin 兼容
      - "mobile"   : 必须是 mobile 或 admin 兼容
    """
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = session.get("user")
            is_mobile_path = request.path.startswith("/m/")

            if not user:
                if is_mobile_path:
                    return redirect(url_for("mobile.login"))
                return redirect(url_for("admin.login"))

            if role:
                user_role = user.get("role")
                if user_role != role and user_role != "admin":
                    if is_mobile_path:
                        return redirect(url_for("mobile.home"))
                    return redirect(url_for("admin.materials"))

            return fn(*args, **kwargs)
        return wrapper
    return deco


def log_action(action, target="", detail=""):
    user = session.get("user") or {}
    db = get_db()
    db.execute(
        "INSERT INTO operation_logs(user_name,action,target,detail,ip) VALUES(?,?,?,?,?)",
        (user.get("display_name") or user.get("username", "anonymous"),
         action, target, detail, request.remote_addr),
    )
    db.commit()

# ============================================================
# 登录后进入的模块（动态）
# 模块 -> 默认路由 endpoint（顺序即菜单顺序）
# ============================================================
PERM_MODULE_HOME = {
    "materials": "admin.materials",
    "wip":       "admin.wip",
    "assets":    "admin.assets",
    "types":     "admin.types",
    "users":     "admin.users",
    "qrcodes":   "admin.qrcodes",
    "records":   "admin.records",
    "logs":      "admin.logs",
    "stats":     "admin.stats",
}

def first_perm_endpoint():
    """
    返回当前用户第一个有 view 权限的模块对应的 endpoint；
    都没有则返回 None。
    admin 账号直接返回 'admin.materials'。
    """
    user = session.get("user") or {}
    if user.get("username") == "admin":
        return "admin.materials"

    for module, endpoint in PERM_MODULE_HOME.items():
        if has_perm(module, "view"):
            return endpoint
    return None

# ============================================================
# 权限系统
# ============================================================

# 模块定义：key -> 支持的动作
PERM_MODULES = {
    "materials": {"view", "edit", "delete"},
    "wip":       {"view", "edit", "delete"},
    "assets":    {"view", "edit", "delete"}, 
    "types":     {"view", "edit", "delete"},
    "users":     {"view", "edit", "delete"},
    "qrcodes":   {"view"},
    "records":   {"view"},
    "logs":      {"view"},
    "stats":     {"view"},
}

# 中文名（用于页面展示）
PERM_MODULE_NAMES = {
    "materials": "低值易耗品管理",
    "wip":       "半成品管理",
    "assets":    "固定资产管理",
    "types":     "物料类别",
    "users":     "人员管理",
    "qrcodes":   "二维码打印",
    "records":   "出入库记录",
    "logs":      "操作日志",
    "stats":     "数据统计",
}


def is_super_admin():
    user = session.get("user") or {}
    return user.get("username") == "admin"


def is_admin_user():
    """当前登录用户是不是超级 admin 账号"""
    user = session.get("user") or {}
    return user.get("username") == "admin"


def has_perm(module: str, action: str = "view") -> bool:
    """
    判断当前登录用户是否有权限
    - admin 账号永远 True
    - 其他用户查 permissions 表
    - action='edit'   要求 can_edit=1
    - action='delete' 要求 can_delete=1（或 can_edit=1 兼容老数据）
    - action='view'   要求 can_view=1 或 can_edit=1
    """
    user = session.get("user")
    if not user:
        return False

    if user.get("username") == "admin":
        return True

    db = get_db()
    row = db.execute(
        "SELECT can_view, can_edit, can_delete FROM permissions WHERE user_id=? AND module=?",
        (user["id"], module),
    ).fetchone()

    if not row:
        return False

    if action == "edit":
        return bool(row["can_edit"])
    if action == "delete":
        return bool(row["can_delete"])
    return bool(row["can_view"])


def get_user_perms(user_id: int) -> dict:
    """读取某用户的全部权限，返回 {module: {'view':bool,'edit':bool,'delete':bool}}"""
    db = get_db()
    rows = db.execute(
        "SELECT module, can_view, can_edit, can_delete FROM permissions WHERE user_id=?",
        (user_id,),
    ).fetchall()
    result = {m: {"view": False, "edit": False, "delete": False} for m in PERM_MODULES}
    for r in rows:
        if r["module"] in PERM_MODULES:
            result[r["module"]] = {
                "view":   bool(r["can_view"]),
                "edit":   bool(r["can_edit"]),
                "delete": bool(r["can_delete"]),
            }
    return result


def save_user_perms(user_id: int, perms: dict):
    """
    写入某用户的权限
    perms 结构：{module: {'view':bool,'edit':bool,'delete':bool}}
    只处理 PERM_MODULES 中定义的模块
    """
    db = get_db()
    for module, actions in PERM_MODULES.items():
        p = perms.get(module, {}) or {}
        view   = 1 if (p.get("view") or p.get("edit")) else 0
        edit   = 1 if (p.get("edit") and "edit" in actions) else 0
        delete = 1 if (p.get("delete") and "delete" in actions) else 0
        db.execute(
            """INSERT INTO permissions(user_id, module, can_view, can_edit, can_delete)
               VALUES(?,?,?,?,?)
               ON CONFLICT(user_id, module)
               DO UPDATE SET can_view=excluded.can_view,
                             can_edit=excluded.can_edit,
                             can_delete=excluded.can_delete""",
            (user_id, module, view, edit, delete),
        )
    db.commit()


def require_perm(module: str, action: str = "view"):
    """
    装饰器：要求当前用户有该权限，否则 403
    用法：@require_perm("materials", "edit")
    """
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not has_perm(module, action):
                # AJAX 请求 → JSON
                if request.path.startswith("/api/") or \
                   request.headers.get("X-Requested-With") == "XMLHttpRequest" or \
                   request.is_json:
                    return jsonify(ok=False, msg="无权限"), 403
                # 页面请求 → 提示页
                return render_template("admin/403.html"), 403
            return fn(*args, **kwargs)
        return wrapper
    return deco