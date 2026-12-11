# Topology-Preserving Generation of Believable IEC 61850 SCD Files for Cyber Deception

Artifact for the ASIACCS 2027 submission of the same title.

The code reads one real IEC 61850 SCD file and generates fake SCD files from it.
The fakes keep the communication topology of the real file, so they can be used as
believable decoys. The pipeline has four stages.

1. Generate 5n candidate fakes with small random changes (IED renaming, IP shifts,
   access point duplication, shadow subscriptions).
2. Check and repair every candidate against 13 consistency rules.
3. Score every pair of files with the similarity measure (Eq. 7 in the paper).
4. Select n fakes that, together with the original, form a clique in which every
   pair scores at or above a threshold theta. Theta starts at 0.995 and is lowered
   in steps of 0.005 (down to 0.50) until such a clique exists.

The notebook then runs the outlier analysis (Isolation Forest and Random Forest),
which tests whether the real file can be picked out from the fakes.

## Repository contents

| Item | What it is |
|------|------------|
| `SOURCE CODE Topology-Preserving Generation of Believable IEC 61850 SCD with isolation-random forest.ipynb` | Main notebook. Full pipeline plus the outlier analysis. Use this one. |
| `SOURCE CODE Topology-Preserving Generation of Believable IEC 61850 SCD.ipynb` | Same pipeline without the outlier analysis. Runs faster. |
| `original helinks SCD File.scd` | Input SCD file 1 (Helinks). |
| `original SS2_20240426a SCD File.scd` | Input SCD file 2 (SS2_20240426a). |
| `fakes from n = 3 for helinks/` | The 3 fakes used for the Helinks figures and tables. |
| `fakes from n =3 for SS2_20240426a/` | The 3 fakes used for the SS2_20240426a figures and tables. |
| `fakes from n = 20 for helinks/` | 20 fakes used for the outlier analysis (Helinks). |
| `fakes from n = 20 for SS2_20240426a/` | 20 fakes used for the outlier analysis (SS2_20240426a). |

The four `fakes from ...` folders are the `fakes/final_fakes/` output folders of
the paper runs, renamed after each run so that the runs do not overwrite each other.
A new run of the notebook writes to `fakes/final_fakes/` again (see Outputs).

### Fakes shown in the paper

Each final fake comes from one of the 5n candidates. The candidate number is
recorded in `selection.json` in each fakes folder.

| Input file | Fake 1 | Fake 2 | Fake 3 |
|------------|--------|--------|--------|
| Helinks | F14 | F2 | F9 |
| SS2_20240426a | F8 | F11 | F5 |

## Requirements

- Python 3.10 or newer
- Jupyter Notebook or JupyterLab
- Packages

```
pip install lxml networkx python-louvain numpy pandas matplotlib scikit-learn
```

scikit-learn is used only by the outlier analysis. python-louvain is used for
community detection. If it is missing, the notebook falls back to the Louvain
implementation in networkx.

## How to run

1. Put the notebook and the input `.scd` file in the same folder.
2. Open the notebook and go to cell 3 (marked `USER INPUTS`).
3. Set `original_scd_path` to the input file name, for example

```
original_scd_path = "original helinks SCD File.scd"
```

4. Run all cells from the top.
5. When asked, enter `n`, the number of final fakes (3 or 20 were used in the paper).

The random seed is set in cell 3 (`seed = 20240426`). Every random draw uses it.

## Outputs

All outputs are written next to the notebook.

| Output | Content |
|--------|---------|
| `fakes/` | All 5n candidate fakes, each with a `.renames.json` file (old IED name to new IED name). |
| `fakes/final_fakes/` | The n selected fakes, `selection.json` (threshold used and candidate mapping) and `similarity_matrix.csv`. |
| `similarity_report.csv` | Similarity of each candidate to the original. |
| `similarity_graph.png` / `.pdf` | Similarity graph with the selected clique. |
| `graph_metrics_comparison.csv` | Graph metrics of the original and the final fakes. |
| `outlier_report.json` | Isolation Forest rank and Random Forest accuracy of the real file. |
| `filesize_comparison_m1.png` | File sizes of the original and the fakes. |

The printed log shows device names, bay names and counts only. It does not print
MAC, IP or APPID values.

The last cell runs an external checker (`fix_report.py`). That file is not part of
this artifact. If it is missing, the cell prints a message and skips the check.

## Notes

- SCD files are parsed with lxml (`huge_tree=True`).
- The consistency rule results are printed as a table (`.` = ok,
  `X` = problem, `R` = reported only).
- The changes applied to each fake are described in Section 4 of the paper.
