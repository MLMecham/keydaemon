# Chart test

A throwaway page for deciding whether the GUI should show macros as flow charts. It isn't part of the package.

**Open `chart.html`** by double-clicking it. Nothing needs to be installed or running.

Look at the three macros under "Compare these", each as **Top to bottom**, **Left to right** and **List**:
- `collect` is the flow chart from the sketch.
- `fight` is a long if / else if chain.
- `recording` is 30 recorded steps. Click the folded box to open it, or turn off "Fold steps".

On the right, switch checks between yes and no. The green path shows what would run.

## What to decide
1. Which view did you look at first, and which did you go back to?
2. `fight` has a mistake in it on purpose. Which view shows it best?
3. Top to bottom, or left to right?
4. Would you rather change a macro here, or in the text file?

If the list keeps winning, the editor can be much simpler.

## Changing the macros
Edit the files in `macros/`, which use the draft format from `PLAN.md`, then run `python make_chart.py`. keydaemon itself doesn't read these files.

<details>
<summary>The mistake in <code>fight</code></summary>

It drinks a potion when `health_ok` is yes. It should be `not health_ok`.
</details>
