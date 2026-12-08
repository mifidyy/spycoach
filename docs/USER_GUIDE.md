# SpyCoach user guide

Tabs: **Players · Viewer · Demos** (background, top right: Study · Bot · Glossary). Tutorial terms carry a hover definition everywhere.

## 1 · Players = the scouting report
Search any of 13.6k players. The page answers "what level is he and what do I do":
* **Level chips** per class (fight-weighted share): level 0 / 1 / **1 inside** / 3 / 4 / 4.1. *1 inside* = level 1 who turns the strafe (tutorial part 5); it is always shown next to level 1 with how often he does it, because it changes the stab (inside instead of circle).
* **One sentence** ("PlayerName mixes: strafes towards you (level 1, 35 %) and side to side at range (level 3, 35 %); sometimes goes around you …; turns the strafe in 12 % of his level-1 fights") and how sure that is.
* **How to stab him**: the tutorial's counter per level he uses, plus what worked best in all demos.
* **Jump to — every demo**: his trickstabs, normal stabs, circle strafes, inside stabs, matadors, glue/backpedal, skipped chances, missed swings, times he got stabbed. Click one → the viewer opens that demo 1.5 s before it and plays it.
* Fights, head to head, demos; the old technique tables are folded into "Technique numbers".

## 2 · Viewer = replay any moment, see what was possible
* **Left: moments** of the player you watch in this demo, filter chips per type (stab types, chances, deaths, fights). `[` / `]` previous / next.
* **Middle: 2D map or 3D** — one toolbar, one status line, one timeline for both. **Arrows**: each player's recorded next second, his labelled with what he is doing ("strafing towards", "turning the strafe", "going around", "side to side"). The camera keeps both of you in view. 3D: real models, ego view at your eyes or free orbit.
* **Right: this moment** — what he is doing (plain words + level), where you are (distance, in front / side / behind, ★ when in stab position), and **what you could do from here**: inside stab, circle strafe, matador, glue stab run as a scripted spy (your speed, the game's movement, human view speed and reaction) against where he really went; dashed arrows to the stab point, "▶ try" plays it (in 3D ego view from the scripted spy's eyes). He does not react to it: it shows that the angle was there, not that the stab was certain.
* **Chances** in the moment list are exactly that test, kept when it reaches stab position within 0.6 s and you neither reached it yourself nor swung.
* Details (distance / angle / keys graphs) are folded at the bottom of the right column.

## Limits
Decoded keys are exact in 97 % of the distinguishable cases (65 % overall); real inputs exist for two players; MGE has 11 demos (spy MGE concepts — edge tracking, looking ahead, deadlock — are defined in the Glossary but not statistically tested); no static props in the geometry; no latency, walls or ducking in the simulator; player bodies are posed procedurally from their velocity (no real third-person animations); the view model uses one real frame of knife_idle.


**Blacklisted maps:** `demo/blacklist.py` (spycore) lists maps whose demos are never used (`tr_walkway`, all `tr_spy*`: training / practice maps). `cstrafe.engage` and `ai.data3` skip them when you rebuild; the web app (fights table, Swipe queue) and the bot loaders also filter data that is already built, so a rebuild is not required for the rule to apply.
