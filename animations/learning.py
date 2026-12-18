"""A short animation about learning: the learning curve and the practice loop.

    manim -qh --media_dir build animations/learning.py Learning
"""
import numpy as np
from manim import *


class Learning(Scene):
    def construct(self):
        # --- Title ---
        title = Text("Learning", font_size=84, weight=BOLD)
        subtitle = Text("how skill actually grows", font_size=32, color=GRAY_B)
        subtitle.next_to(title, DOWN)
        self.play(Write(title), run_time=1.5)
        self.play(FadeIn(subtitle, shift=UP * 0.3))
        self.wait(1)
        self.play(FadeOut(title), FadeOut(subtitle))

        # --- Learning curve ---
        axes = Axes(
            x_range=[0, 10, 1],
            y_range=[0, 10, 2],
            x_length=10,
            y_length=5.5,
            tips=True,
            axis_config={"include_ticks": False, "color": GRAY_C},
        ).shift(DOWN * 0.3)
        x_label = Text("time & practice", font_size=26).next_to(axes.x_axis, DOWN)
        y_label = Text("skill", font_size=26).next_to(axes.y_axis, UP).shift(RIGHT * 0.3)

        def skill(x):
            # Overall S-shaped growth with a few setbacks along the way.
            base = 9 / (1 + np.exp(-0.9 * (x - 5)))
            dips = -0.9 * np.exp(-((x - 3.2) ** 2) / 0.15) - 0.7 * np.exp(-((x - 6.6) ** 2) / 0.12)
            return max(base + dips + 0.4, 0.2)

        ideal = axes.plot(lambda x: 0.9 * x + 0.3, x_range=[0, 10], color=GRAY_D)
        ideal = DashedVMobject(ideal, num_dashes=40)
        ideal_label = Text("what we expect", font_size=22, color=GRAY_B)
        ideal_label.next_to(axes.c2p(7.6, 0.9 * 7.6 + 0.3), DR, buff=0.15)

        real = axes.plot(skill, x_range=[0, 10, 0.02], color=YELLOW, stroke_width=5)
        real_label = Text("what really happens", font_size=22, color=YELLOW)
        real_label.next_to(axes.c2p(8.6, skill(8.6)), UP, buff=0.3)

        self.play(Create(axes), FadeIn(x_label), FadeIn(y_label))
        self.play(Create(ideal), FadeIn(ideal_label), run_time=1.5)

        dot = Dot(color=YELLOW).move_to(axes.c2p(0, skill(0)))
        self.add(dot)
        self.play(
            Create(real),
            MoveAlongPath(dot, real),
            run_time=5,
            rate_func=linear,
        )
        self.play(FadeIn(real_label))

        notes = [
            (1.2, "slow start", UP),
            (3.2, "setback", DOWN),
            (5.0, "breakthrough", LEFT),
            (6.6, "plateau", UL),
        ]
        note_mobs = VGroup()
        for x, txt, direction in notes:
            p = axes.c2p(x, skill(x))
            marker = Circle(radius=0.15, color=BLUE_B, stroke_width=3).move_to(p)
            label = Text(txt, font_size=20, color=BLUE_B).next_to(marker, direction, buff=0.15)
            note_mobs.add(VGroup(marker, label))
        self.play(LaggedStart(*[FadeIn(n, scale=0.8) for n in note_mobs], lag_ratio=0.5), run_time=3)
        self.wait(1.5)

        graph = VGroup(axes, x_label, y_label, ideal, ideal_label, real, real_label, dot, note_mobs)
        self.play(FadeOut(graph))

        # --- The practice loop ---
        loop_title = Text("The learning loop", font_size=44).to_edge(UP)
        steps = ["Try", "Make mistakes", "Reflect", "Adjust"]
        colors = [GREEN, RED, BLUE, ORANGE]
        center = DOWN * 0.4
        positions = [center + UP * 2.0, center + RIGHT * 3.6, center + DOWN * 2.0, center + LEFT * 3.6]
        nodes = VGroup()
        for name, color, pos in zip(steps, colors, positions):
            label = Text(name, font_size=28)
            box = RoundedRectangle(
                corner_radius=0.2, width=label.width + 0.8, height=0.9, color=color, fill_opacity=0.15
            )
            nodes.add(VGroup(box, label).move_to(pos))

        # Clockwise arrows from each node to the next.
        starts = [nodes[0].get_right(), nodes[1].get_bottom(), nodes[2].get_left(), nodes[3].get_top()]
        ends = [nodes[1].get_top(), nodes[2].get_right(), nodes[3].get_bottom(), nodes[0].get_left()]
        arrows = VGroup(*[
            CurvedArrow(a + (b - a) * 0.0, b, angle=-PI / 3, color=GRAY_B, tip_length=0.2)
            for a, b in zip(starts, ends)
        ])
        for arr, a, b in zip(arrows, starts, ends):
            arr.scale(0.85, about_point=(a + b) / 2)

        self.play(Write(loop_title))
        for node, arrow in zip(nodes, arrows):
            self.play(FadeIn(node, scale=0.8), run_time=0.6)
            self.play(Create(arrow), run_time=0.5)

        repeat = Text("repeat", font_size=30, color=YELLOW).move_to(center)
        self.play(FadeIn(repeat))
        for _ in range(2):
            for node in nodes:
                self.play(Indicate(node, scale_factor=1.12), run_time=0.35)
        self.wait(0.5)

        # --- Closing message ---
        self.play(FadeOut(VGroup(loop_title, nodes, arrows, repeat)))
        msg1 = Text("Mistakes aren't the opposite of learning.", font_size=36)
        msg2 = Text("They are part of it.", font_size=44, color=YELLOW).next_to(msg1, DOWN, buff=0.5)
        self.play(Write(msg1), run_time=1.8)
        self.play(FadeIn(msg2, shift=UP * 0.3))
        self.wait(2)
        self.play(FadeOut(msg1), FadeOut(msg2))
