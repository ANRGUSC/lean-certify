/-
lean-certify probe. Run as `lake env lean --run Probe.lean REQUEST OUTPUT` in the project.

It reads the *built* modules, not an export, and writes what the export must agree with:
  * mode "locate": which modules declare theorems, and which declare the requested names;
  * mode "describe": the selected theorems and, for each, its statement together with every
    definition the statement rests on, in the record format of lean4export (values of
    theorems and opaque constants are left out: they do not change what a statement means).
The comparison itself is done by lean-certify, outside Lean.
-/
import Lean
open Lean

structure St where
  names  : Std.HashMap Name Nat := ({} : Std.HashMap Name Nat).insert .anonymous 0
  levels : Std.HashMap Level Nat := ({} : Std.HashMap Level Nat).insert .zero 0
  exprs  : Std.HashMap Expr Nat := {}
  done   : NameHashSet := {}

structure Ctx where
  env : Environment
  out : IO.FS.Handle

abbrev P := ReaderT Ctx <| StateT St IO

def emit (j : Json) : P Unit := do (← read).out.putStrLn j.compress

def nats (xs : List Nat) : Json := .arr (xs.map fun (n : Nat) => (toJson n)).toArray

partial def nameId (n : Name) : P Nat := do
  if let some i := (← get).names[n]? then return i
  let body ← match n with
    | .anonymous => pure ("str", Json.null)
    | .str p s => do pure ("str", Json.mkObj [("pre", toJson (← nameId p)), ("str", Json.str s)])
    | .num p k => do pure ("num", Json.mkObj [("pre", toJson (← nameId p)), ("i", toJson k)])
  let i := (← get).names.size
  modify fun s => { s with names := s.names.insert n i }
  emit (Json.mkObj [body, ("in", toJson i)])
  return i

partial def levelId (l : Level) : P Nat := do
  if let some i := (← get).levels[l]? then return i
  let body ← match l with
    | .succ a => do pure ("succ", toJson (← levelId a))
    | .max a b => do pure ("max", nats [← levelId a, ← levelId b])
    | .imax a b => do pure ("imax", nats [← levelId a, ← levelId b])
    | .param n => do pure ("param", toJson (← nameId n))
    | _ => throw <| IO.userError "level metavariable in a built constant"
  let i := (← get).levels.size
  modify fun s => { s with levels := s.levels.insert l i }
  emit (Json.mkObj [body, ("il", toJson i)])
  return i

partial def exprId (e : Expr) : P Nat := do
  if let .mdata _ b := e then return ← exprId b
  if let some i := (← get).exprs[e]? then return i
  let binder (tag : String) (n : Name) (t b : Expr) : P (String × Json) := do
    pure (tag, Json.mkObj [("name", toJson (← nameId n)), ("type", toJson (← exprId t)),
      ("body", toJson (← exprId b)), ("binderInfo", Json.str "default")])
  let body ← match e with
    | .bvar i => pure ("bvar", toJson i)
    | .sort l => do pure ("sort", toJson (← levelId l))
    | .const n us => do
      pure ("const", Json.mkObj [("name", toJson (← nameId n)), ("us", nats (← us.mapM levelId))])
    | .app f a => do pure ("app", Json.mkObj [("fn", toJson (← exprId f)), ("arg", toJson (← exprId a))])
    | .lam n t b _ => binder "lam" n t b
    | .forallE n t b _ => binder "forallE" n t b
    | .letE n t v b _ => do
      pure ("letE", Json.mkObj [("name", toJson (← nameId n)), ("type", toJson (← exprId t)),
        ("value", toJson (← exprId v)), ("body", toJson (← exprId b)), ("nondep", Json.bool false)])
    | .proj s i b => do
      pure ("proj", Json.mkObj [("typeName", toJson (← nameId s)), ("idx", toJson i), ("struct", toJson (← exprId b))])
    | .lit (.natVal n) => pure ("natVal", Json.str (toString n))
    | .lit (.strVal s) => pure ("strVal", Json.str s)
    | _ => throw <| IO.userError "unsupported expression in a built constant"
  let i := (← get).exprs.size
  modify fun s => { s with exprs := s.exprs.insert e i }
  emit (Json.mkObj [body, ("ie", toJson i)])
  return i

def head (c : ConstantInfo) : P (List (String × Json)) := do
  pure [("name", toJson (← nameId c.name)), ("levelParams", nats (← c.levelParams.mapM nameId)),
    ("type", toJson (← exprId c.type))]

mutual
partial def deps (e : Expr) : P Unit := do
  for c in e.getUsedConstants do constant c

/-- Emit a constant after everything its meaning depends on. -/
partial def constant (n : Name) : P Unit := do
  if (← get).done.contains n then return
  let some c := (← read).env.find? n | throw <| IO.userError s!"constant {n} is used but not declared"
  match c with
  | .ctorInfo v => constant v.induct
  | .recInfo v => for i in v.all do constant i
  | .inductInfo v =>
    for i in v.all do modify fun s => { s with done := s.done.insert i }
    let mut infos := #[]
    for i in v.all do
      let some (.inductInfo iv) := (← read).env.find? i | throw <| IO.userError s!"bad inductive {i}"
      infos := infos.push iv
    let mut ctors := #[]
    for iv in infos do
      deps iv.type
      for k in iv.ctors do
        let some (.ctorInfo cv) := (← read).env.find? k | throw <| IO.userError s!"bad constructor {k}"
        ctors := ctors.push cv
    for cv in ctors do modify fun s => { s with done := s.done.insert cv.name }
    for cv in ctors do deps cv.type
    let ts ← infos.mapM fun iv => do pure <| Json.mkObj ((← head (.inductInfo iv)) ++
      [("numParams", toJson iv.numParams), ("numIndices", toJson iv.numIndices), ("ctors", nats (← iv.ctors.mapM nameId))])
    let cs ← ctors.mapM fun cv => do pure <| Json.mkObj ((← head (.ctorInfo cv)) ++
      [("induct", toJson (← nameId cv.induct)), ("cidx", toJson cv.cidx),
       ("numParams", toJson cv.numParams), ("numFields", toJson cv.numFields)])
    let mut recs := #[]
    let recNames : List Name := v.all.map mkRecName ++
      (List.range v.numNested).map fun (i : Nat) => Name.str v.all.head! s!"rec_{i + 1}"
    for r in recNames do
      if (← read).env.contains r then
        modify fun s => { s with done := s.done.insert r }
        recs := recs.push <| Json.mkObj [("name", toJson (← nameId r))]
    emit <| Json.mkObj [("inductive", Json.mkObj [("types", .arr ts), ("ctors", .arr cs), ("recs", .arr recs)])]
  | _ =>
    modify fun s => { s with done := s.done.insert n }
    deps c.type
    let (tag, extra) ← match c with
      | .defnInfo v => do deps v.value; pure ("def", [("value", toJson (← exprId v.value))])
      | .axiomInfo _ => pure ("axiom", [])
      | .thmInfo _ => pure ("thm", [])
      | .opaqueInfo _ => pure ("opaque", [])
      | _ => pure ("quot", [])
    emit <| Json.mkObj [(tag, Json.mkObj ((← head c) ++ extra))]
end

def kindOf : ConstantInfo → String
  | .thmInfo _ => "a theorem" | .axiomInfo _ => "an axiom" | .defnInfo _ => "a definition"
  | .opaqueInfo _ => "an opaque constant" | .quotInfo _ => "a quotient primitive"
  | .inductInfo _ => "an inductive type" | .ctorInfo _ => "a constructor" | .recInfo _ => "a recursor"

def parseName (s : String) : IO Name :=
  match Syntax.decodeNameLit ("`" ++ s) with
  | some n => pure n
  | none => throw <| IO.userError s!"not a Lean name: {s}"

/-- For the reader only; the comparison uses the structural records. -/
def pretty (env : Environment) (e : Expr) : IO String := do
  try
    let act : MetaM Format := Meta.ppExpr e
    let (f, _, _) ← act.toIO { fileName := "<lean-certify>", fileMap := default } { env := env }
    pure (f.pretty 100)
  catch _ => pure (toString e)

/-- Pieces of other declarations, such as `f.match_1`, `f._proof_2` and `f.match_1.congr_eq_3`. They are
not selected. A theorem that uses one brings it into the export. -/
def isAuxiliary (n : Name) : Bool :=
  n.isInternalDetail || match n with
    | .str p _ | .num p _ => isAuxiliary p
    | .anonymous => false

/-- Theorems that Lean makes by itself for a definition, inductive type or structure. -/
def isGenerated (env : Environment) (n : Name) : Bool :=
  match n with
  | .str p s => env.contains p && ["sizeOf_spec", "inj", "injEq", "hinj", "eq_def", "eq_unfold", "induct", "induct_unfolding",
      "mutual_induct", "fun_cases", "fun_cases_unfolding", "brecOn", "recOn", "casesOn", "noConfusion", "congr_simp"].contains s
  | _ => false

/-- The environment with the project's notation if that can be loaded. Only `pretty` needs it. -/
unsafe def load (mods : Array Import) : IO Environment := do
  try
    enableInitializersExecution
    importModules (loadExts := true) mods {}
  catch _ => importModules mods {}

def strings (j : Json) (k : String) : IO (Array String) :=
  IO.ofExcept <| do (← j.getObjVal? k) |> fromJson? (α := Array String)

def locate (req : Json) : IO Json := do
  let wanted ← (← strings req "theorems").mapM parseName
  let mut rows := #[]
  for m in ← strings req "modules" do
    let mod ← parseName m
    let file ← findOLean mod
    unless ← file.pathExists do
      rows := rows.push <| Json.mkObj [("module", Json.str m), ("built", Json.bool false)]
      continue
    let hidden ← (file.withExtension "olean.private").pathExists
    let (data, _) ← readModuleData file
    let thms := data.constants.foldl (fun n c => if c matches .thmInfo _ then n + 1 else n) (0 : Nat)
    let names := data.constNames
    let found := wanted.filter fun w => names.contains w
    rows := rows.push <| Json.mkObj [("module", Json.str m), ("built", Json.bool true), ("hidden", Json.bool hidden),
      ("theorems", toJson thms), ("declares", .arr (found.map fun n => Json.str n.toString))]
  return Json.mkObj [("modules", .arr rows)]

unsafe def describe (req : Json) (out : IO.FS.Handle) : IO Json := do
  let modNames ← (← strings req "modules").mapM parseName
  let env ← load (modNames.map fun m => { module := m })
  let names ← strings req "theorems"
  let mut chosen : Array Name := #[]
  let mut problems := #[]
  let mut auxiliary := 0
  let mut axioms := #[]
  if names.isEmpty then
    for m in modNames do
      let some idx := env.getModuleIdx? m | continue
      for c in env.header.moduleData[idx.toNat]!.constNames do
        match env.find? c with
        | some (.axiomInfo _) => axioms := axioms.push (Json.str c.toString)
        | some (.thmInfo _) =>
          if isAuxiliary ((privateToUserName? c).getD c) then auxiliary := auxiliary + 1
          else chosen := chosen.push c
        | _ => pure ()
  else
    for s in names do
      let n ← parseName s
      match env.find? n with
      | some (.thmInfo _) => chosen := chosen.push n
      | some c => problems := problems.push <| Json.mkObj [("name", Json.str s), ("problem", Json.str s!"is {kindOf c}, not a theorem")]
      | none => problems := problems.push <| Json.mkObj [("name", Json.str s), ("problem", Json.str "is not declared in the built modules")]
  let run : P (Array Json) := do
    let mut rows := #[]
    for n in chosen do
      constant n
      let text := n.toString
      let some c := env.find? n | continue
      let mod := (env.getModuleIdxFor? n).bind fun (i : ModuleIdx) => env.header.moduleNames[i.toNat]?
      rows := rows.push <| Json.mkObj [("name", Json.str text), ("id", toJson (← nameId n)),
        ("exportable", Json.bool (Syntax.decodeNameLit ("`" ++ text) == some n)),
        ("module", Json.str ((mod.getD .anonymous).toString)), ("statement", Json.str (← pretty env c.type)),
        ("generated", Json.bool (isGenerated env n))]
    return rows
  let (rows, _) ← (run.run { env, out }).run {}
  return Json.mkObj [("theorems", .arr rows), ("problems", .arr problems),
    ("auxiliary_theorems", toJson auxiliary), ("declared_axioms", .arr axioms)]

unsafe def main (args : List String) : IO Unit := do
  let [reqFile, outFile] := args | throw <| IO.userError "usage: Probe REQUEST OUTPUT"
  initSearchPath (← findSysroot)
  let req ← IO.ofExcept (Json.parse (← IO.FS.readFile reqFile))
  let mode ← IO.ofExcept (req.getObjValAs? String "mode")
  IO.FS.withFile outFile .write fun out => do
    let answer ← if mode == "locate" then locate req else describe req out
    out.putStrLn (Json.mkObj [("probe", answer.setObjVal! "lean" (Json.str Lean.versionString))]).compress
