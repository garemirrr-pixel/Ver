"""Example scene. Render with:

    manim -qm --media_dir build animations/hello_scene.py HelloScene
"""
from manim import *


class HelloScene(Scene):
    def construct(self):
        title = Text("Hello from @claude!", font_size=56)
        circle = Circle(radius=1.5, color=BLUE).next_to(title, DOWN)
        square = Square(side_length=2.5, color=ORANGE).move_to(circle)

        self.play(Write(title))
        self.play(Create(circle))
        self.play(Transform(circle, square))
        self.play(Rotate(circle, angle=PI / 2))
        self.play(FadeOut(circle), title.animate.scale(1.2).set_color(YELLOW))
        self.wait(1)
