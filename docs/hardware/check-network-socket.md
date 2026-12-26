# Check 1: does the network socket fit our board?

**10 minutes, at a computer. You need no knowledge of electronics.** You compare the maker's drawing with ours. A mistake here would mean a socket
that cannot be put into the finished board. The maker's website refuses automated reading, so a person has to look.

1. **Open the drawing** in a browser: <https://cdn.amphenol-cs.com/media/wysiwyg/files/drawing/rjhse538x.pdf>. If it does not open, search the web for
   `Amphenol RJHSE5380 drawing`. The drawing's title or number must say **RJHSE538X** or **RJHSE5380**.
2. **Find the part with only holes in it,** usually called "recommended PCB layout". Turn the page until the two large holes (posts) are above the
   pins, as below: the cable side is then up.
3. **Which side is it drawn from?** Look for words near the holes. "Component side" or "top view" means from above, like ours. "Solder side" or
   "bottom view" means from below. Often it does not say.
4. **Which row starts further left?** Of the two rows of small holes, ours is the one nearer the posts. Do not flip the page or a copy of it.
5. **Compare the six distances,** each from the center of a hole or row to the center of the next.

![The holes of the network socket seen from above, with the six distances A to F and the row that starts further left](img/network-socket.svg)

| | Distance | Ours, mm | Inches | In the drawing |
|---|---|---|---|---|
| **A** | one pin to the next, sideways, across the two rows | **1.02** | .040 | |
| **B** | between the two rows of pins | **1.78** | .070 | |
| **C** | between the two posts | **12.70** | .500 | |
| **D** | from the posts to the nearer row of pins | **2.54** | .100 | |
| **E** | between the two shield holes | **16.26** | .640 | |
| **F** | from the shield holes to that same nearer row | **0.89** | .035 | |

**The same means: no more than 0.05 mm (.002 inch) apart.** Two pins in the *same* row are twice A apart: 2.03 mm (.080).

**What to answer** ("I can't tell" is a good answer to any of these; please do not guess):
- the drawing's number and revision letter, or "it does not open";
- **seen from:** "above", "below" or "I can't tell", with the words you found;
- **the row that starts further left:** "the one nearer the posts", "the other one" or "I can't tell";
- **the distances:** "all six are the same", or the letter and the number you read, for example "C is 12.50".

If the drawing gives the sizes of the holes, copy them too. Ours: 0.89 mm (pins), 3.25 mm (posts), 1.57 mm (shield holes).
If you can, send the drawing or a screenshot of the holes with your answer; please do not put it into the repository.
