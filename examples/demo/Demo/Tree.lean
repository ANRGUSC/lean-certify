/-! A nested inductive type, a structure with projections, and a proof by structural recursion. -/

namespace Demo

inductive Rose (α : Type) where
  | node : α → List (Rose α) → Rose α

structure Range where
  lo : Nat
  hi : Nat
  ordered : lo ≤ hi

def Range.width (r : Range) : Nat := r.hi - r.lo

theorem Range.lo_add_width (r : Range) : r.lo + r.width = r.hi := by
  have := r.ordered
  unfold width
  omega

inductive Tree where
  | leaf : Tree
  | node : Tree → Nat → Tree → Tree

def Tree.size : Tree → Nat
  | leaf => 0
  | node l _ r => l.size + 1 + r.size

def Tree.mirror : Tree → Tree
  | leaf => leaf
  | node l x r => node r.mirror x l.mirror

theorem Tree.size_mirror (t : Tree) : t.mirror.size = t.size := by
  induction t with
  | leaf => rfl
  | node l x r ihl ihr => simp only [mirror, size, ihl, ihr]; omega

private theorem hidden (t : Tree) : t.mirror.mirror = t := by
  induction t with
  | leaf => rfl
  | node l x r ihl ihr => simp only [Tree.mirror, ihl, ihr]

theorem Tree.mirror_mirror (t : Tree) : t.mirror.mirror = t := hidden t

end Demo
