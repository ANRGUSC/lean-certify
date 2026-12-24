"""Read a lean4export NDJSON file: what it declares, on which axioms, with which statements.

The reader is stricter than the format. An export whose indices are not consecutive, whose
names are not unique or whose constants are used before they are declared could mean one
thing here and another to a checker, so it is refused.
"""

from __future__ import annotations

import hashlib
import json
from array import array
from dataclasses import dataclass, field

STANDARD_AXIOMS = ("propext", "Classical.choice", "Quot.sound")
NATIVE_AXIOMS = ("Lean.trustCompiler", "Lean.ofReduceBool", "Lean.ofReduceNat")

BVAR, SORT, CONST, APP, LAM, PI, LET, PROJ, NAT, STR = range(10)


class ExportError(Exception):
    """The file is not a complete export that can be audited."""


def _unique(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ExportError("an object repeats a key")
    return d


def _h(*parts: bytes) -> bytes:
    h = hashlib.blake2b(digest_size=20)
    for p in parts:
        h.update(len(p).to_bytes(8, "little"))
        h.update(p)
    return h.digest()


def _int(n: int) -> bytes:
    return b"%d" % n


def axiom_class(name: str) -> str:
    """standard, sorry, native or project."""
    if name in STANDARD_AXIOMS:
        return "standard"
    if name == "sorryAx":
        return "sorry"
    if name in NATIVE_AXIOMS or "_native" in name.split("."):
        return "native"
    return "project"


@dataclass(slots=True)
class Decl:
    kind: str
    name: int
    types: list  # expressions that fix the meaning
    values: list  # expressions that only a checker needs
    shape: bytes  # everything else that fixes the meaning
    members: tuple
    axioms: frozenset = frozenset()
    meaning: bytes = b""


@dataclass
class Export:
    meta: dict = field(default_factory=dict)
    probe: dict | None = None
    records: int = 0
    sha256: str = ""
    size: int = 0

    def __post_init__(self):
        self.names = [()]
        self._name_ids = {(): 0}
        self.levels = [_h(b"zero")]
        self.kind = bytearray()
        self.a = array("Q")
        self.b = array("Q")
        self.table: list = []
        self.decls: dict[int, Decl] = {}
        self._hashes: dict[int, bytes] = {}

    # ---- reading

    @classmethod
    def read(cls, path, partial: bool = False) -> "Export":
        """`partial` reads the probe's file, which leaves proofs out and ends with a probe record."""
        self = cls()
        digest = hashlib.sha256()
        lineno = 0
        try:
            with open(path, "rb") as f:
                for lineno, raw in enumerate(f, 1):
                    digest.update(raw)
                    self.size += len(raw)
                    if not raw.endswith(b"\n"):
                        raise ExportError("the last line is cut off")
                    self._line(json.loads(raw, object_pairs_hook=_unique), lineno, partial)
        except ExportError as e:
            raise ExportError(f"line {lineno}: {e}") from None
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as e:
            raise ExportError(f"line {lineno} is not a record this reader knows ({type(e).__name__}: {e})") from None
        self.sha256 = digest.hexdigest()
        if not partial and not self.meta:
            raise ExportError("the file has no metadata record")
        return self

    def _line(self, r, lineno, partial):
        if "ie" in r:
            return self._expr(r)
        if "in" in r:
            return self._name(r)
        if "il" in r:
            return self._level(r)
        if len(r) != 1:
            raise ExportError("unknown record")
        (tag, v), = r.items()
        if tag == "meta":
            if lineno != 1:
                raise ExportError("a second metadata record")
            self.meta = v
        elif tag == "probe" and partial:
            self.probe = v
        else:
            if not partial and not self.meta:
                raise ExportError("the file does not begin with a metadata record")
            self._decl(tag, v, partial)

    @staticmethod
    def _index(value, bound):
        if type(value) is not int or not 0 <= value < bound:
            raise ExportError(f"index {value!r} is not defined yet")
        return value

    def _next(self, value, expected):
        if type(value) is not int or value != expected:
            raise ExportError(f"index {value!r} where {expected} was due")

    def _name(self, r):
        self._next(r["in"], len(self.names))
        if len(r) != 2:
            raise ExportError("unknown name record")
        if "str" in r:
            v = r["str"]
            part = v["str"]
            if type(part) is not str:
                raise ExportError("a name component is not a string")
        else:
            v = r["num"]
            part = v["i"]
            if type(part) is not int:
                raise ExportError("a numeric name component is not a number")
        name = self.names[self._index(v["pre"], len(self.names))] + (part,)
        if name in self._name_ids:
            raise ExportError(f"the name {show(name)} has two indices")
        self._name_ids[name] = len(self.names)
        self.names.append(name)

    def _name_bytes(self, i) -> bytes:
        return repr(self.names[self._index(i, len(self.names))]).encode("utf-8", "surrogatepass")

    def _level(self, r):
        self._next(r["il"], len(self.levels))
        if len(r) != 2:
            raise ExportError("unknown level record")
        lv = lambda i: self.levels[self._index(i, len(self.levels))]
        if "succ" in r:
            h = _h(b"succ", lv(r["succ"]))
        elif "param" in r:
            h = _h(b"param", self._name_bytes(r["param"]))
        else:
            tag = "max" if "max" in r else "imax"
            x, y = r[tag]
            h = _h(tag.encode(), lv(x), lv(y))
        self.levels.append(h)

    def _expr(self, r):
        n = len(self.kind)
        self._next(r["ie"], n)
        if len(r) != 2:
            raise ExportError("unknown expression record")
        ix = self._index
        if "app" in r:
            v = r["app"]
            k, a, b = APP, ix(v["fn"], n), ix(v["arg"], n)
        elif "const" in r:
            v = r["const"]
            a = len(self.table)
            self.table.append((ix(v["name"], len(self.names)), tuple(ix(u, len(self.levels)) for u in v["us"])))
            k, b = CONST, 0
        elif "lam" in r or "forallE" in r:
            tag = "lam" if "lam" in r else "forallE"
            v = r[tag]
            k, a, b = (LAM if tag == "lam" else PI), ix(v["type"], n), ix(v["body"], n)
        elif "bvar" in r:
            k, a, b = BVAR, r["bvar"], 0
        elif "sort" in r:
            k, a, b = SORT, ix(r["sort"], len(self.levels)), 0
        elif "letE" in r:
            v = r["letE"]
            a = len(self.table)
            self.table.append((ix(v["type"], n), ix(v["value"], n), ix(v["body"], n)))
            k, b = LET, 0
        elif "proj" in r:
            v = r["proj"]
            a = len(self.table)
            self.table.append((ix(v["typeName"], len(self.names)), v["idx"]))
            k, b = PROJ, ix(v["struct"], n)
        elif "natVal" in r or "strVal" in r or "byteArrayVal" in r:
            tag = next(t for t in ("natVal", "strVal", "byteArrayVal") if t in r)
            if type(r[tag]) is not str:
                raise ExportError("a literal is not written as a string")
            a = len(self.table)
            self.table.append((tag, r[tag]))
            k, b = (NAT if tag == "natVal" else STR), 0
        elif "mdata" in r:
            # Metadata has no meaning: give the node the content of the expression inside.
            i = ix(r["mdata"]["expr"], n)
            k, a, b = self.kind[i], self.a[i], self.b[i]
        else:
            raise ExportError("unknown expression record")
        self.kind.append(k)
        self.a.append(a)
        self.b.append(b)

    def _decl(self, tag, v, partial):
        self.records += 1
        ex = lambda i: self._index(i, len(self.kind))
        params = lambda c: _h(*(self._name_bytes(p) for p in c["levelParams"]))
        if tag == "inductive":
            types, ctors, recs = v["types"], v["ctors"], v["recs"]
            shape = [b"inductive"]
            for c in types:
                shape += [self._name_bytes(c["name"]), params(c), _int(c["numParams"]), _int(c["numIndices"])]
                shape += [self._name_bytes(k) for k in c["ctors"]]
            for c in ctors:
                shape += [self._name_bytes(c["name"]), params(c), self._name_bytes(c["induct"]), _int(c["cidx"]),
                          _int(c["numParams"]), _int(c["numFields"])]
            d = Decl("inductive", types[0]["name"], [ex(c["type"]) for c in types + ctors],
                     [] if partial else [ex(c["type"]) for c in recs] + [ex(u["rhs"]) for c in recs for u in c["rules"]],
                     _h(*shape), tuple(self._index(c["name"], len(self.names)) for c in types + ctors + recs))
        elif tag in ("thm", "def", "opaque", "axiom", "quot"):
            value = [ex(v["value"])] if "value" in v else []
            if not partial and tag in ("thm", "def", "opaque") and not value:
                raise ExportError(f"{tag} without a value")
            types = [ex(v["type"])]
            if tag == "def":
                types, value = types + value, []
            d = Decl(tag, v["name"], types, value, _h(tag.encode(), self._name_bytes(v["name"]), params(v)),
                     (self._index(v["name"], len(self.names)),))
        else:
            raise ExportError(f"unknown declaration kind {tag!r}")
        for m in d.members:
            if m in self.decls:
                raise ExportError(f"{show(self.names[m])} is declared twice")
        for m in d.members:
            self.decls[m] = d
        semantic, sem_lits = self._refs(d.types)
        checked, chk_lits = self._refs(d.values)
        axioms, meanings = set(), []
        if tag == "axiom":
            axioms.add(show(self.names[d.name]))
        for refs, is_semantic in ((semantic, True), (checked, False)):
            for m in refs:
                other = self.decls.get(m)
                if other is None:
                    raise ExportError(f"{show(self.names[d.name])} uses {show(self.names[m])}, which is not declared before it")
                if other is d:
                    if tag != "inductive":
                        raise ExportError(f"{show(self.names[d.name])} uses itself")
                    continue
                axioms |= other.axioms
                if is_semantic:
                    meanings.append(other.meaning)
        # A string literal stands for a term built with these constants.
        for need, on in (("String.ofList", sem_lits | chk_lits), ("Char.ofNat", sem_lits | chk_lits)):
            if on:
                other = self.lookup(need)
                if other is not None and other is not d:
                    axioms |= other.axioms
        d.axioms = frozenset(axioms)
        d.meaning = _h(d.shape, *(self.expr_hash(e) for e in d.types), *sorted(set(meanings)))

    # ---- expressions

    def _refs(self, roots) -> tuple[set, bool]:
        """Constants named in the expressions, and whether a string literal occurs."""
        out, seen, stack, strings = set(), set(), list(roots), False
        kind, a, b, table = self.kind, self.a, self.b, self.table
        while stack:
            e = stack.pop()
            if e in seen:
                continue
            seen.add(e)
            k = kind[e]
            if k == APP or k == LAM or k == PI:
                stack.append(a[e])
                stack.append(b[e])
            elif k == CONST:
                out.add(table[a[e]][0])
            elif k == LET:
                stack.extend(table[a[e]])
            elif k == PROJ:
                # The structure is not listed: the exporter does not either, and a well-typed
                # argument leads to it through the constants of its type.
                stack.append(b[e])
            elif k == STR:
                strings = True
        return out, strings

    def expr_hash(self, root) -> bytes:
        """A digest that ignores binder names, binder kinds and metadata."""
        memo, stack = self._hashes, [root]
        kind, a, b, table = self.kind, self.a, self.b, self.table
        while stack:
            e = stack[-1]
            if e in memo:
                stack.pop()
                continue
            k = kind[e]
            if k in (APP, LAM, PI):
                kids = (a[e], b[e])
            elif k == LET:
                kids = table[a[e]]
            elif k == PROJ:
                kids = (b[e],)
            else:
                kids = ()
            todo = [c for c in kids if c not in memo]
            if todo:
                stack.extend(todo)
                continue
            stack.pop()
            tag = _int(k)
            if k == CONST:
                n, us = table[a[e]]
                extra = [self._name_bytes(n)] + [self.levels[u] for u in us]
            elif k == BVAR:
                extra = [_int(a[e])]
            elif k == SORT:
                extra = [self.levels[a[e]]]
            elif k in (NAT, STR):
                t, text = table[a[e]]
                extra = [t.encode(), text.encode("utf-8", "surrogatepass")]
            elif k == PROJ:
                n, i = table[a[e]]
                extra = [self._name_bytes(n), _int(i)]
            else:
                extra = []
            memo[e] = _h(tag, *extra, *(memo[c] for c in kids))
        return memo[root]

    # ---- questions

    def lookup(self, name) -> Decl | None:
        """By dotted text or by component tuple."""
        i = self._name_ids.get(parse_name(name) if isinstance(name, str) else name)
        return None if i is None else self.decls.get(i)

    def format_version(self) -> str:
        return str(self.meta.get("format", {}).get("version", ""))


_KINDS = {"thm": "theorem", "def": "definition", "opaque": "opaque constant", "axiom": "axiom",
          "quot": "quotient primitive", "inductive": "inductive type"}


def kind_name(d: Decl | None) -> str:
    return "missing" if d is None else _KINDS[d.kind]


def _plain(part: str) -> bool:
    return bool(part) and not part[0].isdigit() and all(c.isalnum() or c in "_'!?" or ord(c) > 0x2070 for c in part)


def show(name: tuple) -> str:
    return ".".join(str(p) if isinstance(p, int) else p if _plain(p) else f"«{p}»" for p in name) or "[anonymous]"


def parse_name(text: str) -> tuple:
    parts, i = [], 0
    if text.endswith("."):
        raise ValueError(f"not a Lean name: {text}")
    while i < len(text):
        if text[i] == "«":
            j = text.find("»", i)
            if j < 0:
                raise ValueError(f"not a Lean name: {text}")
            parts.append(text[i + 1:j])
            i = j + 1
            if i < len(text) and text[i] != ".":
                raise ValueError(f"not a Lean name: {text}")
        else:
            j = text.find(".", i)
            j = len(text) if j < 0 else j
            p = text[i:j]
            if not p:
                raise ValueError(f"not a Lean name: {text}")
            parts.append(int(p) if p.isascii() and p.isdigit() else p)
            i = j
        i += 1
    return tuple(parts)
