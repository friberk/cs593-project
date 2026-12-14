---- MODULE Top ----
EXTENDS Naturals
VARIABLES L_x, y
L == INSTANCE Leaf WITH x <- L_x
LStep(p) == L!Step(p) /\ UNCHANGED y
Other == LET Twice(a) == a + a IN y' = Twice(y)
vars == <<L_x, y>>
Keep == UNCHANGED vars
====
