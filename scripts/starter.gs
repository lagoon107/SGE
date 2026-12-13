// Makes a blue circle and thick blue line going downwards, one from the middle and one from the top left.
// middle:radius(20):blue
// (0,0):line(50, y, THICK * 5):blue

obj "player" = (0,0):radius(20):
"player":blue
"player":create_collider(CIRCLE, 20, 20)

obj "box" = MIDDLE:rect(40, 40):
"box":red
"box":create_collider(BOX, 40, 40)

"box":[is_collided_with("player")]print("Player collision!")

"player":[
    [is_pressed(W)]move(-150, y, DELTA)
    [is_pressed(A)]move(-150, x, DELTA)
    [is_pressed(S)]move(150, y, DELTA)
    [is_pressed(D)]move(150, x, DELTA)
]
