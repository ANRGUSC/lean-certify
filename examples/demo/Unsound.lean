/-! Lean builds this file, and none of these theorems is proved. -/

namespace Unsound

theorem unfinished : 1 + 1 = 3 := sorry

/-- The `sorry` is one step away. -/
theorem relies_on_unfinished : 2 = 3 := unfinished

axiom oracle : ∀ n : Nat, n = 0

theorem from_oracle : (5 : Nat) = 0 := oracle 5

theorem by_compiler : 123 * 456 = 56088 := by native_decide

def notATheorem : Nat := 5

end Unsound
