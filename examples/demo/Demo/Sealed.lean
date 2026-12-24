module

/-! A file of the module system: Lean stores its private parts in a second compiled file. -/

namespace Demo

def twice (n : Nat) : Nat := n + n

theorem twice_even (n : Nat) : twice n % 2 = 0 := by unfold twice; omega

public theorem self_add_even (n : Nat) : (n + n) % 2 = 0 := twice_even n

end Demo
