/-! Statements about core types. Their proofs use `omega`, `simp` and `decide`. -/

namespace Demo

theorem two : 1 + 1 = 2 := rfl

theorem add_swap (a b c : Nat) : a + (b + c) = b + (a + c) := by omega

theorem reverse_twice (xs : List α) : xs.reverse.reverse = xs := by simp

theorem mask (x : BitVec 8) : (x &&& 0) = 0 := by simp

theorem greeting : ("a" ++ "b").length = 2 := by decide

theorem choice_free (p : Prop) (h : ¬¬p) : p := Classical.byContradiction h

end Demo
