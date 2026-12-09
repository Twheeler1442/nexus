# The 90-second demo

v2 note: the demo bot is named Echo and reaches Adult after the simulated month; to show raising from scratch, open the page in a fresh browser and hatch a new bot.

`python -m mnemo demo --open` teaches MNEMO 30 days of a simulated person (about 180 messages, under a minute on a laptop), then opens the interface with that mind loaded. Every step below works offline.

| Time | Do | Point at | Say |
|---|---|---|---|
| 0:00 | Nothing, let it idle | The face, the eight stages around it, the header | "This is a personal neural network. It has read about 180 messages from one person and has grown to about 170 thousand parameters. Everything runs on this laptop." |
| 0:10 | Point to the left panel | Things you love, can't stand, what wears on you, people | "Everything here was learned from conversation. The underline is confidence." |
| 0:20 | Type `ugh my landlord is ignoring me again` and send | The stages lighting up in order, the caption under the face | "Each message goes through perceive, remember, revise, learn, recall, anticipate, verify and choose. You're watching the real trace for this message." |
| 0:35 | Point to the reply and the predicted approval on the thumbs | The right panel, "How you like replies" | "It wrote three candidate replies and its own reward model, trained on this person's thumbs, picked one." |
| 0:45 | Type `actually I don't like hockey anymore` | The rose flash, the "I changed my mind about" list, hockey moving to can't stand | "Self-correction: the old belief is superseded, and every training example about hockey is relabelled, so the network unlearns it too." |
| 1:00 | Start typing `i really` and pause | The grey ghost text | "That completion comes from a language model of how this person writes. Its vocabulary grows with theirs." Press Tab. |
| 1:10 | Point to the brain panel | Expert blocks, parameter counts, falling error curves, "How I grew" | "Each block is an expert, each dot a hidden unit. When inputs stop fitting, it grows a new expert or widens one, without changing what it already computes." |
| 1:20 | Type `forget about hockey` | The counts dropping, the profile updating | "And it can forget exactly: the messages are erased and every network is rebuilt without them." |
| 1:30 | Stop | | "Evaluated on 12 held-out simulated people with confidence intervals and ablations. It's in the README." |

## Recording it

* Browser at 1440x900, dark system theme, zoom 100%.
* `python -m mnemo demo --data demo_data --days 30 --seed 3 --open` gives the same person every time.
* With `ANTHROPIC_API_KEY` set, replies are written by Claude and still chosen by MNEMO; say so if you record that way.
