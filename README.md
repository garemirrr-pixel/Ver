# Ver — animation videos made with code

Write **`@claude`** in an issue or pull request comment and describe the video
you want. Claude writes the animation code (Manim, MoviePy, Matplotlib),
renders it with ffmpeg, and commits the MP4 to [`videos/`](videos/).

Example issue comment:

> @claude make a 15-second animation of a sine wave being drawn, with the
> title "Waves" fading in at the start.

- Code for each video: `animations/`
- Finished videos: `videos/`
- Rules Claude follows: [`CLAUDE.md`](CLAUDE.md)
- Workflow: [`.github/workflows/claude.yml`](.github/workflows/claude.yml)

When you ask from an **issue**, Claude pushes to a new branch (`claude/issue-N-…`)
and gives you a link to open a pull request. Merge it to get the video into `main`.
When you ask from a **pull request**, Claude commits straight to that PR's branch.

To render locally: `pip install -r requirements.txt` (plus ffmpeg, Cairo, Pango),
then `manim -qm --media_dir build animations/hello_scene.py HelloScene`.

## Chat app

`docs/index.html` is a simple chat page for talking to Claude. Each chat is a
GitHub issue labeled `chat`. Claude's replies appear as they come in, and
videos play inline. Open it via GitHub Pages (Settings → Pages → branch, `/docs`
folder), or just download the file and open it in a browser. On first use, paste
your own fine-grained GitHub token (this repo only; Issues read/write, Contents
read). The token is stored only in your browser.

### Password instead of a token

The chat can ask for a shared password instead of a token. Add two repository
secrets, `CHAT_TOKEN` (a fine-grained token: this repo, Issues read/write,
Contents read) and `CHAT_PASSWORD`. Then run **Actions → Set chat password → Run
workflow**. It saves the token, locked with the password, to `docs/access.json`.
Run it again whenever you change either secret. Messages sent this way appear on
GitHub under the account that owns `CHAT_TOKEN`.
