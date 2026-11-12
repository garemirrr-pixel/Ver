# Instructions for Claude

This repo is for making short **animation videos (MP4) with code**. When someone
asks `@claude` for a video, do this:

1. **Write the animation as code** in `animations/<short_name>.py`.
   - Default tool: **Manim Community** (`from manim import *`). See
     `animations/hello_scene.py` for an example.
   - Other tools installed: MoviePy (editing/joining clips, text, audio),
     Matplotlib (`matplotlib.animation` for charts/plots), NumPy, Pillow, ffmpeg.
   - LaTeX is installed, so `MathTex` / `Tex` work.
2. **Render it**, putting scratch output in `build/` (git-ignored):
   ```bash
   manim -qh --media_dir build animations/<short_name>.py <SceneName>
   ```
   Quality flags: `-ql` 480p, `-qm` 720p, `-qh` 1080p (default to `-qh`
   unless the video is long; use `-qm` if the file gets big).
3. **Copy the final MP4 into `videos/`** with a clear name, e.g.
   `videos/<short_name>.mp4`. Only finished videos go in `videos/`.
4. Check it with `ffprobe` (duration, resolution) and make sure the file is
   **under 50 MB** (GitHub rejects files over 100 MB). If it is too big, lower
   the quality or shorten it.
5. **Commit both the source (`animations/…py`) and the video (`videos/…mp4`)**
   and push, then reply with a short summary: what the video shows, its length
   and resolution, and a **full link to the MP4 on the branch you pushed**:
   `https://github.com/<owner>/<repo>/blob/<branch>/videos/<short_name>.mp4`
   (the chat app in `docs/` finds this link and plays the video inline).

Requests often come from the chat app (`docs/index.html`), so each issue is a
conversation: read the earlier messages, and if someone asks for changes to a
video you already made, edit that same animation file and re-render it.

Keep videos short (under ~60 s) unless asked otherwise. Don't commit `build/`.
