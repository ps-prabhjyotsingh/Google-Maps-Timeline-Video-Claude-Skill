---
name: timeline-travel-video
description: Turn a Google Maps Timeline export (Timeline.json) into a vertical 9:16 travel animation, with a satellite globe, a glowing dot drawing each trip in its own colour, and a running km counter. Use this whenever someone wants a travel timeline video, a year-in-travel recap, an animated map of their trips, a "where I went this year" reel, or shares a Timeline.json or a reel of that style, even if they never say "skill" or "animation".
---

# Timeline travel video

Makes a silent 1080×1920, 30 fps MP4 (28 s by default) from a phone's Google Maps Timeline export. The look: NASA Blue Marble satellite ground on a real globe, thin borders, a dark fade behind heavy white type, one colour per trip, a big running distance counter, and a closing globe with every route on it. Only free imagery is used, with no API keys.

`scripts/` does the work. Your part is judgement: naming places properly, checking that the trips are right, and looking at the frames.

## Workflow

Run from the skill folder, or use full paths. Put `--work` and `--out` somewhere the user owns, not inside the installed skill.

1. **Set up once.** In a virtual environment if the system Python is locked: `python3 -m pip install -r requirements.txt`, then `python3 scripts/setup_assets.py` (about 110 MB to download, 430 MB in `~/.cache/timeline-travel-video`). It needs `registry.npmjs.org` and `raw.githubusercontent.com`. If the network blocks them, say so instead of swapping in map tiles that need a licence.

2. **Find the trips.** `python3 scripts/detect_trips.py Timeline.json --year 2026 --out work`
   It reads the Android and iPhone formats, finds home, and writes `work/plan.json` and `work/tracks.json`. The output lists each trip, its stops, and trips that fell just short of the distance cut-off.

3. **Fix the plan.** Edit `work/plan.json` before rendering. Automatic names come from the nearest sizeable town, so they are often close but wrong. See below.

4. **Look before rendering.** `python3 scripts/render.py --work work --preview` draws a contact sheet; open it. For a closer look at one moment: `--at 12.5`. Check that names are right, labels are readable, and every trip has its time on screen.

5. **Render once.** `python3 scripts/render.py --work work --out output/travel-2026.mp4`. Expect roughly one second of computing per frame per core: 840 frames take about 2 minutes on 8 cores and 9 on 2. If the environment stops long commands, run it in the background. Then pull a few frames from the finished file and look at them.

6. **Hand over** the video with the trip list (dates and km), so the user can spot a wrong trip before posting.

## Fixing the plan

- **Names.** For each stop marked `<- check name`, work out from its coordinates what the place is: a park, an island, a small town. The trip `name` should be what the traveller would call it ("The Algarve", not "Lagos"). If you are not sure of a place, keep the town name or ask; a wrong name in someone's own travel video is obvious to them.
- **Stops.** Set `"hide": true` on labels that add nothing, such as an airport town. Add a stop with `label`, `lat`, `lon`, `minor` when a highlight is missing; it appears when the dot first gets there. `"side": "l" | "r" | "t" | "b"` forces a label's side.
- **Dropping or reordering trips.** Give every trip you keep `"track": N`, its original position counting from 0, and correct `summary`, which is plain text.
- **Pace.** `"seconds"` on a trip fixes its screen time, and top-level `"seconds"` sets the whole length. Past about 14 trips in 28 s it gets breathless and the script warns: raise `--min-km`, merge, or go longer.
- **Miles.** Set `"units": "mi"`. Trip `km` values stay in km.
- **Words.** `title` is two lines, and `{braces}` colour a word. `end_title` and `summary` (two lines at most) are the closing card.
- **Home moved, or detected wrongly.** Rerun step 2 with `--home LAT,LON`.

## What the numbers mean

Distance is the cleaned GPS route during trips, including local driving while away; ordinary days at home don't count. Where GPS dropped out in flight, the route is the shortest path. A trip is any outing that gets `--min-km` (default 80) from home. A trip under way on January 1 starts there, so its outbound flight belongs to the previous year. Tell the user about these when they affect their total.

## Privacy

A Timeline file shows where someone lives, works and sleeps. Points within 15 km of home are moved to the city centre, and stops are rounded to about 1 km, so the video does not reveal the address. Beyond that:

- Never commit, upload or share `Timeline.json`, `plan.json` or `tracks.json`. `.gitignore` blocks them; keep it that way.
- Long stays at a relative's or partner's place are private too. Label the city, never the house.
- If the plan prints "not home yet at the end of the data", mention that posting now tells people the home is empty.

## If the user shares a reference reel

Look at it for style before you start: pacing, type, colours, what is labelled. This renderer already covers the common "travel timeline" look. Match differences through the plan first, and change `STYLE` or the colours in `scripts/render.py` only for what the plan can't do. Don't reuse the reel's audio or branding; the MP4 is silent so that people can add a track in the app they post to.

## Checking a change to the scripts

`python3 tests/test_detect.py` runs trip detection on an invented traveller in both export formats. `python3 tests/make_sample.py sample/Timeline.json` writes that sample for trying a render without anyone's real data.
