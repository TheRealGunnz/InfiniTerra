
import re

_WS = {" ", "\t", "\n"}

class _P:
    def __init__(self, s: str):
        self.s, self.i = s, 0

    def peek(self, s: str) -> bool:
        return self.s.startswith(s, self.i)

    def text(self, stops: tuple) -> str:
        j = self.i
        while self.i < len(self.s) and not any(self.peek(x) for x in stops):
            self.i += 1
        return self.s[j:self.i]

    def quoted(self) -> str:
        out = []
        depth = 0
        while self.i < len(self.s):
            c = self.s[self.i]
            if depth == 0 and c == '"':
                self.i += 1
                return "".join(out)
            if c == "{":
                depth += 1
            elif c == "}":
                depth = max(0, depth - 1)
            elif c == "\\" and self.i + 1 < len(self.s):
                self.i += 1
                c = self.s[self.i]
            out.append(c)
            self.i += 1
        return "".join(out)

    def pattern(self) -> str:
        j = self.i
        depth = 0
        while self.i < len(self.s):
            if self.i - j >= 200:
                break
            c = self.s[self.i]
            if depth == 0:
                if self.s.startswith("::", self.i) or c == "]":
                    break
                if c == "}":
                    break
                if c == "[":
                    k = self.i + 1
                    while k < len(self.s) and self.s[k] in _WS:
                        k += 1
                    if k < len(self.s) and self.s[k] == '"':
                        break
                if c == "{":
                    depth += 1
            elif c == "}":
                depth = max(0, depth - 1)
            self.i += 1
        return self.s[j:self.i].strip()

    def ident(self) -> str:
        j = self.i
        while self.i < len(self.s) and re.match(r"[\w$]", self.s[self.i]):
            self.i += 1
        return self.s[j:self.i]

    def display(self):
        if not self.peek("["):
            return None
        self.i += 1
        while self.i < len(self.s) and self.s[self.i] in _WS:
            self.i += 1
        if self.i >= len(self.s) or self.s[self.i] != '"':
            return None
        self.i += 1
        t = self.quoted()
        while self.i < len(self.s) and self.s[self.i] in _WS:
            self.i += 1
        if not self.peek("||"):
            return None
        self.i += 2
        while self.i < len(self.s) and self.s[self.i] in _WS:
            self.i += 1
        f = ""
        if self.i < len(self.s) and self.s[self.i] == '"':
            self.i += 1
            f = self.quoted()
        other = None
        while self.i < len(self.s) and self.s[self.i] in _WS:
            self.i += 1
        if self.peek("||"):
            self.i += 2
            while self.i < len(self.s) and self.s[self.i] in _WS:
                self.i += 1
            if self.i < len(self.s) and self.s[self.i] == '"':
                self.i += 1
                other = self.quoted()
        while self.i < len(self.s) and self.s[self.i] in _WS:
            self.i += 1
        if self.i < len(self.s) and self.s[self.i] == "]":
            self.i += 1
        return (t, f, other)

    def chain(self):
        path = self.ident()
        while self.i < len(self.s) and self.s[self.i] == ".":
            self.i += 1
            path += "." + self.ident()
        ops = []
        while self.peek("::"):
            self.i += 2
            if self.peek("and") or self.peek("or"):
                self.i -= 2
                break
            if self.peek("~"):
                self.i += 1
                ops.append(("regex", self.pattern()))
            elif self.peek("="):
                while self.i < len(self.s) and self.s[self.i] == "=":
                    self.i += 1
                ops.append(("eq", [self.ident()]))
            elif self.peek(">") or self.peek("<"):
                c = self.s[self.i]
                self.i += 1
                if self.i < len(self.s) and self.s[self.i] == "=":
                    c += "="
                    self.i += 1
                num = ""
                while self.i < len(self.s) and (self.s[self.i].isdigit() or self.s[self.i] == "."):
                    num += self.s[self.i]
                    self.i += 1
                ops.append(("cmp", (c, float(num or 0))))
            else:
                name = self.ident()
                args = []
                while self.i < len(self.s) and self.s[self.i] in _WS:
                    self.i += 1
                if self.i < len(self.s) and self.s[self.i] == "(":
                    self.i += 1
                    while self.i < len(self.s):
                        while self.i < len(self.s) and self.s[self.i] in _WS | {","}:
                            self.i += 1
                        if self.i < len(self.s) and self.s[self.i] == ")":
                            self.i += 1
                            break
                        if self.i < len(self.s) and self.s[self.i] in "\"'":
                            q = self.s[self.i]
                            self.i += 1
                            args.append(self.quoted() if q == '"' else self._sq())
                        else:
                            j = self.i
                            while self.i < len(self.s) and self.s[self.i] not in ",)":
                                self.i += 1
                            args.append(self.s[j:self.i].strip())
                ops.append((name, args))
        return (path, ops)

    def _sq(self) -> str:
        out = []
        while self.i < len(self.s) and self.s[self.i] != "'":
            out.append(self.s[self.i])
            self.i += 1
        self.i += 1
        return "".join(out)

    def expr(self):
        chains = [self.chain()]
        while self.peek("::"):
            self.i += 2
            if self.peek("and"):
                self.i += 3
                if self.peek(":"):
                    self.i += 2
                chains.append(("and", self.chain()))
            elif self.peek("or"):
                self.i += 2
                if self.peek(":"):
                    self.i += 2
                chains.append(("or", self.chain()))
            else:
                self.i -= 2
                break
        disp = self.display()
        return ("expr", chains, disp)

    def items(self, stops):
        out = []
        while self.i < len(self.s) and not any(self.peek(x) for x in stops):
            if self.peek("{?"):
                self.i += 2
                out.append(("group", self.items(("?}",))))
                if self.peek("?}"):
                    self.i += 2
            elif self.peek("{"):
                self.i += 1
                out.append(self.expr())
                if self.i < len(self.s) and self.s[self.i] == "}":
                    self.i += 1
            else:
                out.append(("text", self.text(("{",) + stops)))
        return out

def _parse(template: str):
    return _P(template).items(())

def _get(ctx, path: str):
    cur = ctx
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, (list, tuple)) and part.isdigit():
            cur = cur[int(part)] if int(part) < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur

def _truthy(v) -> bool:
    if v is None or v is False:
        return False
    if isinstance(v, (list, dict, tuple, str)):
        return len(v) > 0
    if isinstance(v, (int, float)):
        return v != 0
    return bool(v)

def _sbytes(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return ""

def _timefmt(n) -> str:
    try:
        s = int(float(n))
    except (TypeError, ValueError):
        return ""
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h}h:{m:02d}m" if h else f"{m}m:{s:02d}s"

_SMALLCAPS = dict(zip("abcdefghijklmnopqrstuvwxyz",
                      "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"))

def _apply_op(v, op, ctx):
    name, args = op
    a0 = args[0] if args else None
    if name == "join":
        return (a0 or ", ").join(str(x) for x in v) if isinstance(v, (list, tuple)) else v
    if name == "title":
        return str(v).title() if v else None
    if name in ("sbytes", "bytes", "bytes2"):
        return _sbytes(v)
    if name == "sbitrate":
        return _sbytes(v)
    if name == "time":
        return _timefmt(v)
    if name == "first":
        return v[0] if isinstance(v, (list, tuple)) and v else None
    if name == "string":
        return "" if v is None else str(v)
    if name == "exists":
        return _truthy(v)
    if name == "isfalse":
        return v is False
    if name == "istrue":
        return v is True
    if name == "eq":
        return str(v).lower() == str(a0).lower()
    if name == "cmp":
        c, num = args
        try:
            n = float(v)
            return {">": n > num, "<": n < num,
                    ">=": n >= num, "<=": n <= num}[c]
        except (TypeError, ValueError):
            return False
    if name == "regex":
        try:
            import regex as _rx
            return bool(_rx.search(str(a0), str(v or "")[:2000],
                                   _rx.I, timeout=0.05))
        except Exception:
            return False
    if name == "lower":
        return str(v).lower() if v is not None else None
    if name == "upper":
        return str(v).upper() if v is not None else None
    if name == "smallcaps":
        return "".join(_SMALLCAPS.get(c, c) for c in str(v or ""))
    if name == "replace":
        if len(args) >= 2:
            return str(v or "").replace(args[0], args[1])
        return v
    if name == "truncate":
        try:
            n = int(a0 or 0)
            s = str(v or "")
            return s[:n] + ("…" if len(s) > n else "") if n else s
        except (TypeError, ValueError):
            return v
    if name == "translate":
        if len(args) >= 2 and len(args[0]) == len(args[1]):
            tr = {ord(f): t for f, t in zip(args[0], args[1])}
            return str(v or "").translate(tr)
        return v
    if name in ("sort", "lsort", "rsort"):
        if not isinstance(v, (list, tuple)):
            return v
        return sorted(v, key=lambda x: str(x).lower(), reverse=(name == "rsort"))
    if name == "unique":
        if not isinstance(v, (list, tuple)):
            return v
        seen, out = set(), []
        for x in v:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out
    if name == "remove":
        if isinstance(v, (list, tuple)):
            return [x for x in v if str(x) not in args]
        return v
    if name == "in":
        return str(v) in args
    if name == "length":
        try:
            return len(v)
        except TypeError:
            return 0
    if name == "star":
        try:
            return "⯪" * min(100, max(0, int(round(float(v)))))
        except (TypeError, ValueError):
            return ""
    if name == "date":
        return v
    if name == "languageCode":
        return v
    if name in ("where", "each"):
        return []
    return v

def _chain_value(chain, ctx):
    path, ops = chain
    v = _get(ctx, path)
    for op in ops:
        v = _apply_op(v, op, ctx)
    return v

def _expr_value(chains, ctx):
    first = chains[0]
    result = _chain_value(first, ctx)
    for extra in chains[1:]:
        comb, chain = extra
        rhs = _chain_value(chain, ctx)
        result = (result and rhs) if comb == "and" else (_truthy(result) or rhs)
    return result

def _render_nodes(nodes, ctx) -> tuple[str, bool]:
    out = []
    has_value = False
    for kind, *rest in nodes:
        if kind == "text":
            out.append(rest[0])
        elif kind == "expr":
            chains, disp = rest
            v = _expr_value(chains, ctx)
            if disp:
                s = disp[0] if _truthy(v) else (
                    disp[2] if disp[2] is not None and v is None else disp[1])
                out.append(render(s, ctx))
                if s:
                    has_value = True
            else:
                out.append("" if v is None else str(v) if not isinstance(v, bool) else "")
                if _truthy(v):
                    has_value = True
        elif kind == "group":
            sub, ok = _render_nodes(rest[0], ctx)
            if ok:
                out.append(sub)
                has_value = True
    return "".join(out), has_value

from .cache import TTLCache as _TTL
_cache = _TTL(ttl=86400, maxsize=256)

def render(template: str | None, ctx: dict) -> str:
    if not template or len(template) > 4096:
        return ""
    nodes = _cache.get(template)
    if nodes is None:
        nodes = _parse(template)
        _cache[template] = nodes
    text, _ = _render_nodes(nodes, ctx)
    return re.sub(r"[ \t]+\n", "\n", text).rstrip()
