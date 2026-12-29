# Google Maps Timeline Video: a Claude skill

Turn your Google Maps Timeline into a vertical travel video: a satellite globe, a glowing dot that draws every trip in its own colour, and a running distance counter. Ask [Claude Code](https://code.claude.com/docs) for it in one sentence, or run the Python scripts yourself.

![Frames from a video made with the invented sample data](docs/preview.jpg)

*Made from invented sample data (`tests/make_sample.py`), not a real person's trips.*

- 1080×1920, 30 fps MP4, 28 seconds by default, silent so you can add your own track
- Finds your trips, stops, dates and layovers from the export, on Android and iPhone
- Plans the pacing and camera by itself, from a day trip to a flight around the world
- Uses only free imagery, with no API keys or accounts
- The scripts run on your computer and don't upload your location file

## Add it to Claude Code

Pick **one** of these. You need Python 3.10 or later.

### Option 1: one command (easiest)

Inside Claude Code 2.1.275 or later:

```
/plugin install timeline-travel-video --marketplace ps-prabhjyotsingh/Google-Maps-Timeline-Video-Claude-Skill
```

On an older version, use two commands:

```
/plugin marketplace add ps-prabhjyotsingh/Google-Maps-Timeline-Video-Claude-Skill
/plugin install timeline-travel-video@timeline-travel-video
```

### Option 2: clone it into your skills folder

```bash
git clone https://github.com/ps-prabhjyotsingh/Google-Maps-Timeline-Video-Claude-Skill.git ~/.claude/skills/timeline-travel-video
```

To update later: `git -C ~/.claude/skills/timeline-travel-video pull`

### Option 3: clone it anywhere and link it

Handy if you want to change the code:

```bash
git clone https://github.com/ps-prabhjyotsingh/Google-Maps-Timeline-Video-Claude-Skill.git
cd Google-Maps-Timeline-Video-Claude-Skill && ./install.sh
```

Then start a new Claude Code session. The skill is available in every project; type `/skills` to check that it's listed.

## Make a video

**1. Export your Timeline from your phone** and copy the file to your computer.

- **Android:** Settings → Location → Location services → Timeline → Export Timeline data
- **iPhone:** Google Maps → profile photo → Settings → Personal content (or Location & privacy) → Export Timeline data

Menu names vary by phone and app version.

**2. Ask Claude Code:**

> Make a travel video for 2026 from ~/Downloads/Timeline.json

You can ask for changes in the same way: "use miles", "make it 40 seconds", "leave out the Paris trip", "call trip 3 Summer in Lisbon".

**3. Check the trips** Claude lists before you post. The first run downloads about 110 MB of map data. A 28-second video then takes roughly 2–3 minutes on an 8-core computer and longer on fewer cores.

## Use it without Claude

```bash
git clone https://github.com/ps-prabhjyotsingh/Google-Maps-Timeline-Video-Claude-Skill.git
cd Google-Maps-Timeline-Video-Claude-Skill
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/setup_assets.py                                    # once, about 110 MB
python scripts/detect_trips.py ~/Downloads/Timeline.json --year 2026 --out work
# edit work/plan.json: place names, colours, title
python scripts/render.py --work work --preview                    # contact sheet
python scripts/render.py --work work --out output/travel-2026.mp4
```

No Timeline to hand? `python tests/make_sample.py sample/Timeline.json` writes an invented one. ffmpeg is used if you have it; otherwise a bundled copy is. [SKILL.md](SKILL.md) lists everything you can change in the plan.

## Privacy

Your Timeline shows where you live and work. **Never commit or share the file.** `.gitignore` blocks Timeline, plan and video files, points near home are drawn at the city centre, and stops are rounded to about 1 km. If you're still travelling, remember that posting shows you're away.

When you use the skill through Claude Code, Claude sees what the scripts print, such as your trips, dates and stops.

## Credits

- Imagery: [NASA Blue Marble](https://earthobservatory.nasa.gov/features/BlueMarble), through the [@freetiler/nasa-bluemarble](https://www.npmjs.com/package/@freetiler/nasa-bluemarble) tile package
- Borders: [Natural Earth](https://www.naturalearthdata.com), public domain
- Place names: [GeoNames](https://www.geonames.org) (CC BY 4.0), through [geonamescache](https://pypi.org/project/geonamescache/)
- Typeface: [Archivo](https://github.com/Omnibus-Type/Archivo), SIL Open Font License

The assets are downloaded at setup and are not part of this repository. Code: [MIT](LICENSE).
