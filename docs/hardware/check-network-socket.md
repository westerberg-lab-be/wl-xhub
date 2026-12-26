# Check 1: does the network socket fit our board?

**10 minutes, at a computer. You need no knowledge of electronics.** You compare five numbers in the maker's drawing with ours. A mistake here would
mean a socket that cannot be put into the finished board. The maker's website refuses automated reading, so a person has to look.

1. **Open the drawing** in a browser: <https://cdn.amphenol-cs.com/media/wysiwyg/files/drawing/rjhse538x.pdf>. If it does not open, search the web for
   `Amphenol RJHSE5380 drawing`. The drawing's title or number must say **RJHSE538X** or **RJHSE5380**.
2. **Find the part with only holes in it,** usually called "recommended PCB layout" or "PCB footprint". It looks like the picture below. It may be
   turned or mirrored: that does not matter, the distances stay the same.
3. **Compare the five distances.** Each one goes from the center of one hole to the center of the next, or from row to row.

![The holes of the network socket seen from above, with the five distances A to E](img/network-socket.svg)

| | Distance | Ours, mm | The same in inches | In the drawing |
|---|---|---|---|---|
| **A** | one pin to the next, sideways | **1.02** | .040 | |
| **B** | between the two rows of pins | **1.78** | .070 | |
| **C** | between the two large posts | **12.70** | .500 | |
| **D** | from the posts to the nearer row of pins | **2.54** | .100 | |
| **E** | between the two shield holes | **16.26** | .640 | |

**The same means: no more than 0.05 mm (.002 inch) apart.** If the drawing gives the distance between two pins in the *same* row, it is twice A: 2.03 mm (.080).

**What to answer:** the drawing's number and revision letter, and one of these:
- "All five are the same."
- "Different:" and the letter with the number you read, for example "C is 12.50".
- "I could not find" and the letter, or "It does not open".

If the drawing also gives the size of the holes, copy the three sizes too. Ours are 0.89 mm (pins), 3.25 mm (posts) and 1.57 mm (shield holes).
If you can save the drawing, send the file along with your answer; please do not put it into the repository.
