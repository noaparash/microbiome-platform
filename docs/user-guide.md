# User guide

For researchers using the website. No programming needed.

## Start the website (on your own computer)

In VS Code: **Terminal → New Terminal**, then:

```powershell
.venv\Scripts\flask.exe --app microplatform.web run
```

Wait for `Running on http://127.0.0.1:5000`, open that address in your
browser, and keep the terminal open. To stop the website, press **Ctrl+C** in the
terminal.

## An analysis in four steps

1. **Upload.** On the home page you can pick your question ("Which bacteria
   differ between my groups?"). The upload box then names the files that
   question needs. Drop your files: which one is the counts table, the labels
   file or the metabolite table is detected automatically.
2. **Data check.** You see what was found: samples, taxa, taxonomy depth,
   sparsity, read depth and label type. Red problems block the analysis and
   say how to fix them. Amber warnings (for example, a sample with far more
   reads than the rest, or samples low on reads or on taxa detected) do not block it.
3. **Plan.** A task is recommended, with the reasons. You can choose
   another. If a task needs a file you have not uploaded, it says which one,
   and you can add a labels file or a metabolite table right there. You can
   also choose the **taxonomy level** (see below); species is the default.
4. **Results.** After you click Run, the analysis runs on the server and the
   page shows "Running…". You can close the page: it updates by itself, and
   the link shown there brings you back to the results at any time. When it is
   done you get a summary, figures, the processed table and a record of every
   setting used. (If the lab has switched email on, you can also leave your
   address to receive the link; it is deleted once the email is sent.)

## Taxonomy level

MIPMLP groups the bacteria at one taxonomy level before any tool runs, and every tool of the
analysis uses that table. Species is the default (the MIPMLP paper's setting). The Plan step offers
every level from phylum down to the deepest one your table names for most taxa; if your table names
species for only some taxa, "species" groups the rest at their deepest named rank.

- A coarser level merges bacteria into fewer features: findings name genera (or families…) instead
  of species.
- **Phylum and class** leave few features, so iMic and GIMIC (which turn each sample into an image of
  the taxonomy tree) are less informative there. At phylum, GIMIC cannot measure distances at all and
  says so.
- **miMic at phylum** runs as usual, except in one case: its first test passes, but its tree test finds no
  significant kingdom or phylum, so its next step would be class, which a phylum-level table does not have. Then it
  stops with a message asking you to choose class or a finer level. (If its first test does not pass, it runs as
  usual and applies only the plain leaf test.)
- **miMic below species** runs its test and shows its results, but not its cladogram and its
  real-vs-shuffled figure: the authors' plotting code needs species level.
- The data overview (composition, diversity, sparsity) does not change with the level: it describes
  your uploaded table. To see composition at a finer level, use "Show composition at" in the overview.
- A table that is already preprocessed (used as it is) is not grouped again, so it has no level.

## Which files each task needs

| Task | Tool | Files |
|---|---|---|
| Just preprocess | MIPMLP | counts table |
| Find bacteria that differ between groups | miMic | counts + labels (two groups, three or more groups, or a continuous label) |
| Predict the outcome | iMic | counts + labels (two groups) |
| See how samples group | GIMIC | counts (labels optional, for colouring) |
| Link bacteria to metabolites | LOCATE | counts + metabolite table (at least 20 samples in both) |

## Three or more groups with miMic

miMic was written for two groups or a continuous label. With three or more groups the platform runs
**miMic itself, unchanged, on the pairs of groups you compare**, and adds an overview of every pair
around it. This part is a platform extension, and the page says so. It works in two stages.

**Stage 1: the overview of every pair.** When you run "Find bacteria that differ" on labels with three
or more groups, the platform first compares every pair of groups at every taxonomy level, from phylum
to species, and at miMic's leaves. For each pair and level it counts the taxa that differ (a plain
per-level Mann-Whitney test, with the Benjamini-Hochberg false-discovery correction applied inside that pair and that level) and shows
the counts as one chart per level, with the numbers as a table. This is a **map of where to look**. It is
not miMic's result: it does not include miMic's a-priori (gate) test or its tree test. The chart for the leaves
uses miMic's own leaf test, so it is the closest to what miMic would report.

**Stage 2: miMic on the comparisons.** miMic runs only on comparisons, and there are two ways to make one:

- **Plan one before you start** (optional, under "Plan a comparison" in the Plan step). Put one or more groups
  on each side (for example B + C against A), or leave both sides empty. Because you declared it before
  seeing any result, it is tested at **p < 0.05**. The page records when you declared it, and only a
  comparison declared before the first overview is accepted as planned.
- **Choose pairs after you see the overview.** Tick the pairs you want and press the button under the chart. A pair
  chosen after seeing the chart is tested at a stricter level: **0.05 × (pairs chosen together ÷ all pairs)**.
  With three groups there are three pairs, so one chosen pair is tested at p < 0.0167 and all three together at
  p < 0.05. This controls the average rate of false findings over the comparisons you chose (the
  approach of Benjamini and Bogomolov for results selected after looking at the data), not the chance of
  any single false finding. **Each pair is compared once**: choosing it again, or choosing it after it was
  planned, is not offered, because a second look at the same pair with a looser level would defeat the purpose.

Every comparison is one run of miMic with its own page section: its level and the reason for it, the
cladogram (tree), the table of taxa found by miMic's tree test, and the taxa found only by the leaf test (shown
separately and not counted as miMic's result). In the tree, **blue means higher in side A and red higher in
side B**; circles without a name are taxa at higher levels on the path to a taxon that was found. If miMic's
a-priori (gate) test does not pass for a comparison, its tree test does not run (the table is empty) but the leaf test
does, and the tree still shows those leaves; the page and `comparison.txt` say which happened.

Running the analysis again keeps what you declared and compared (the page keeps a history), so a
comparison cannot be "re-planned" after the overview was shown. A comparison that failed part-way can be chosen again
if no result was saved for it. Replacing the labels file of an existing analysis does not reset that history:
to start over, upload the data again as a new analysis.

**If the tree is missing.** miMic draws its tree and its real-vs-shuffled check after its test. If its own drawing
code fails (seen on a table with about 56,000 species, and on tables with only a few bacteria), the results are
still shown, with every figure that was drawn, and this message under "How to read these results" (it is the
same on the page, in `report.html` and in the ZIP):

> miMic's tree (cladogram) was not drawn, because miMic's own code failed while drawing. The test results are complete: the findings and the tables are not affected.

If the real-vs-shuffled figure is also missing, it reads: "miMic's tree (cladogram) and real-vs-shuffled figure
were not drawn, because miMic's own code failed while drawing. The test results are complete: the findings and the
tables are not affected." The error and the function it came from are in the analysis record. An error in
miMic's test itself still stops the run, with an error message.

**Long tables.** miMic tests every bacterium, then draws its tree and runs its RP/SP check, so the time grows quickly
with the number of bacteria. When the table has 10,000 bacteria or more, the Plan step shows this warning in the
miMic card, before you press Run (the number is your table's):

> This table has 12,345 bacteria, so miMic may take a long time: from about half an hour to several hours on the largest tables. It runs in the background, so you can close this page and come back to it later with the same link. To make it faster, choose a coarser taxonomy level, such as genus or family.

In the package, `mp.analyze` gives the same warning as a `UserWarning`, with "It runs in this session until it
finishes." in place of the sentence about the background. For scale (two groups, the whole analysis on a shared
server): 1,000 bacteria took about 2 minutes, 3,000 about 6 minutes and 8,000 about 23 minutes; the table
with about 56,000 species took about 6 hours, and its tree was not drawn (see `docs/run-times.md`). To shorten the run, choose a coarser
taxonomy level, such as genus or family, in the Plan step: fewer bacteria are tested and drawn.

**In the download.** The ZIP has a folder per comparison with a short `comparison.txt` (the threshold and why,
the result of the gate test, and the counts) and its pictures; its tables are under the same folder name in
`0_tables`. The overview's charts are in `1_results/pairs_overview`, and their tables in
`0_tables/1_results/pairs_overview` (`counts_per_pair`, `taxa_per_pair`, and `kruskal_wallis`: a Kruskal-Wallis test
over all the groups for each taxon).

**For a methods section** (adapt as needed): "Differences between groups were tested with miMic (Shtossel et al.,
Genome Biol 2024), run unchanged on each comparison. With three or more groups, every pair of groups was first
compared at each taxonomic level with the Mann-Whitney test, with Benjamini-Hochberg correction (Benjamini and
Hochberg, J R Stat Soc B 1995) applied within each pair and level; this overview was used only to choose
comparisons. Comparisons declared before the overview was seen were tested at p < 0.05; pairs chosen after it
were tested at 0.05 x k/m for k chosen pairs among m (Benjamini and Bogomolov, J R Stat Soc B 2014)."

## File formats

**Counts table** (CSV or TSV): one row per sample, one column per bacterium, with
read counts or relative abundances. The first column holds the sample IDs (named
`ID`). Each column's lineage is given in one of two ways.

Either a **last row** named `taxonomy`:

```
ID,       ASV1,          ASV2,          …
sample1,  120,           0,             …
sample2,  37,            5,             …
taxonomy, k__Bacteria;…, k__Bacteria;…, …
```

or the **column names** themselves (a very common export; empty ranks such as `p__`
are fine, and the same lineage may appear in two columns):

```
ID,         k__Bacteria;p__Firmicutes;…, k__Bacteria;p__;c__;…, …
ERR1549010, 0.0312,                      0,                     …
ERR1549011, 0,                           0.0047,                …
```

Both give exactly the same analysis; the data check says which one was found.

**YaMAS output (16S)**: upload YaMAS's two files together, as YaMAS wrote them.
`otu.csv` has one row per OTU (its ID first) and one column per sample, with read
counts; `taxonomy.csv` has the same OTU IDs and a `Taxon` column (other columns, such
as `Confidence`, are ignored).

```
OTU,     sample1, sample2, …
a1f3c9…, 120,     0,       …
```

```
OTU,     Taxon,                          Confidence
a1f3c9…, d__Bacteria; p__Firmicutes; …,  0.98
```

They are recognised by their shape (any file names, any order) and joined into one
counts table. Each lineage is written in the standard form with the lab's
`normalize_taxonomy_name` (ranks as `k__…;p__…;…`, `D_0__` and `d__` prefixes
converted, classifier confidences such as `(0.71)` removed, empty taxonomy as
"Unassigned"). The **read counts are kept** (not turned into percentages), so the data
check and the quality figures see the sequencing depth, and MIPMLP does the
normalisation. OTUs that end up with the same lineage stay separate columns: MIPMLP
groups them (its sub-PCA uses the differences among them), and richness in the data
overview counts OTUs. The pair counts as one file: with a labels file and a metabolite
table, that is four files. Every sample is kept as uploaded; if some sample IDs end in
`_1` or `_2`, the data check notes how many (in case they mark copies of the same sample,
which you would remove before uploading).

**MetaPhlAn 4 output (shotgun)**: upload the table as MetaPhlAn wrote it (a merged table with one
column per sample, the same table turned so samples are rows, or one sample's profile). It is
recognised by MetaPhlAn's `#mpa_…` line or its `clade_name` header. MetaPhlAn lists every rank
(kingdom, phylum, … species, SGB); only the **species** are kept, since the other ranks are sums of
the species (or, for SGBs, splits of them) and would count the same reads again. Lineages are written
in the standard form, and an `UNCLASSIFIED` row is left out (the data check gives its share).

- **Read counts (preferred):** MetaPhlAn's estimated reads (`metaphlan … -t
  rel_ab_w_read_stats`, or a table made from them). They are kept as counts, so the depth checks work
  and MIPMLP normalises them as it does 16S counts. Confirmed on a real counts file (a public sample).
- **Relative abundance (%)**, MetaPhlAn's default: used as it is, and the data check says what
  that limits. There is no sequencing depth, and MIPMLP's log (log10 of the value + 0.1) brings
  species below about 0.1% close to the value for "absent".

**Labels file** (optional): sample IDs in the first column, and the outcome in
a column named `Tag`. Binary (sick/healthy), categorical (a few groups) and
continuous (a number such as age) are all recognised.

```
ID,      Tag
sample1, 1
sample2, 0
```

**Metabolite table** (optional, for linking bacteria to metabolites): sample
IDs in the first column, the same as in the counts table, then one column per
metabolite with the measured concentrations or intensities. Do not
log-transform them: 0 means "not detected", and the platform normalises the
values the way the LOCATE paper does. A table is recognised as metabolites
when it has at least 3 numeric columns and no `Tag` column.

```
ID,      Acetate, Butyrate, …
sample1, 5210.4,  830.2,    …
sample2, 4480.0,  0,        …
```

Templates of all three are on the website (in every error message, and under
"What should my files look like?"). Excel files must be saved as CSV first
(File → Save As → CSV UTF-8).

## What you get

- **The processed table** (CSV): MIPMLP's output, one row per sample.
- **Data quality** (read counts only): sequencing depth per sample, and **reads vs taxa
  detected**, one dot per sample. Samples below 25% of the median on either axis (or under 1,000
  reads) fall in a shaded band and are coloured and named; low on both usually means a failed
  sample. Few taxa with normal reads can be real, so check before removing a sample.
- **Figures**: each as PNG, SVG (with editable text) and an interactive HTML
  file that works offline, each with a CSV of the exact data plotted.
- **"Download everything"**: one ZIP. Open **`report.html`** first: one page, which works
  offline, with every figure and its caption. Then read **`README.txt`**, which says what is in
  each folder and in each table. **`0_tables`** holds the tables to open (CSV): the processed table
  directly in it, and the others under the same folder names as their pictures. `1_results`,
  `2_data_quality` and `3_description` hold one PNG per figure. `9_more` holds the rest: the SVG, the
  interactive pages (unzip the download before opening them), the CSV with the exact numbers drawn in
  each picture, next to its SVG, your input files, and the reproducibility record (every setting and
  version).
  - `0_tables/1_results`: the tool's result tables.
  - `0_tables/2_data_quality/qc_per_sample.csv`, one row per sample: `sample`, `group`, `reads` (empty
    unless the table is read counts), `taxa_detected`, `species_detected` (empty if the table names no
    species) and `flag` (within range, low reads, low taxa, low on both or no reads; empty without reads).
  - `0_tables/3_description`: `alpha_diversity_per_sample.csv` (`sample`, `group`, `shannon`,
    `richness`), `beta_bray_curtis_distances.csv` (every sample against every sample),
    `beta_pcoa_coordinates.csv` (`sample`, `group`, `PCo1` up to `PCo10`),
    `beta_pcoa_explained_variance.csv` (`axis`, `share_of_variation`),
    `composition_bars/<n>_<rank>_percent.csv` (each sample's % of every taxon of that rank), and the
    group tests drawn on a figure (`*_tests.csv`).

  A table with negative values (already log-transformed or z-scored) has no per-sample tables, and with
  fewer than 3 samples there are no distance or PCoA tables; the `README.txt` says so.
- **A data overview**, the same for every task, at the end of the results. It
  holds the standard figures that describe a microbiome dataset. They are
  **mostly descriptive**. When your samples form groups (a labels file with
  two or more groups), the two diversity figures add the lab's group tests.
  These are **exploratory**: computed on your uploaded data, not corrected
  across the whole report, and not the tools' findings.
  - **Composition of each sample** (in the lab's figure style): on the left a
    stacked bar per sample, by phylum, sorted by Firmicutes; on the right one
    bar with the mean of all samples. Every phylum found gets its own colour.
    The legend lists the taxa when there are up to 20; with more there is no
    legend: hover over a segment in the interactive view for its name and share,
    and the CSV lists every one. Each bar is the sample's whole
    total (100%): abundance your table does not name to a phylum is its own
    light-grey segment, **Not named at phylum**, as at the finer levels (only
    if your table has any). Your file's name is the heading of the image (PNG
    at 300 dpi, and SVG).
  - **Average composition:** a pie, one per group. The colours match the bars.
  - **Show the figures for: All samples | Split by label:** at the top of "Description of your data", when your
    labels make at least two groups (binary or categorical; with no labels, a continuous label or a single group
    there is nothing to switch). "Split by label" is what the page shows by default. "All samples" draws the same
    figures with every sample together, exactly as for a run without labels: one average pie, alpha diversity as
    one box, one PCoA with no group colours, no ellipses and no group tests, and, under "Look at one taxon", the
    bar per sample without the box per group. It changes only these figures (the composition pies, alpha
    diversity, PCoA and the box under "Look at one taxon"): the composition bars, taxa per sample, prevalence,
    what a tool found and the tables stay the same. Your choice of level and taxon is kept when you switch, and
    the switch is kept when you change level or taxon. `report.html` has both views with the same switch, and
    the ZIP keeps the all-samples figures in `all_samples` folders (see "The results ZIP" in the README).
  - **Composition at a finer level:** the composition figures open at the run's level (species unless
    you chose another in Plan; phylum for a table used as it is). Above them, "Show composition at"
    switches the bars and the pie between phylum and each finer level your table names (class, order,
    family, genus, species). Every level is drawn with the run, so switching re-runs nothing, and it does
    not change the analysis level (see "Taxonomy level"). At every level each taxon found gets its own
    colour (at species that can be hundreds: the legend is left out above 20), and **Not named at
    <level>** (light grey) is the abundance your table does not name down to that level (including
    "unclassified" or "uncultured"), so each bar is still 100% of the sample. At genus and species the
    grey can be large: taxa named only to a coarser level. Names are kept as your table writes them
    (GTDB suffixes included); where two taxa share a name, the family is added.
  - **Look at one taxon:** under the composition figures, pick a level and start typing a name: the list
    holds every taxon your table names at that level, most abundant first ("uncultured", "unclassified" and
    similar are not offered: they are not one taxon). "Show" draws one bar per sample, the taxon's share of
    that sample's whole total, highest to lowest (hover for the reads, for a table of counts); with groups,
    also a box per group with every sample as a dot. The line under it says in how many samples the taxon
    is found, and its mean and median share. It is descriptive only, with no test (to find bacteria that
    differ between groups, run miMic). Taxa are counted and named as in the composition figures. The data
    (CSV) has each sample's share and its reads (or, for relative abundances, the table's own value).
  - **Alpha diversity:** Shannon index and richness, as a box per group with
    every sample shown. With groups: the test is chosen by normality
    (Shapiro-Wilk in each group: t-test or ANOVA if every group looks normal,
    otherwise Mann-Whitney U or Kruskal-Wallis; with three or more groups an
    overall test plus every pair). Brackets show Benjamini-Hochberg (FDR)
    corrected p-values (*** < 0.001, ** < 0.01, * < 0.05, ns). "Tests (CSV)"
    has every p-value, corrected p-value and Cohen's d. Richness is counted
    without rarefaction, so it also reflects sequencing depth.
  - **Beta diversity:** a PCoA map of Bray-Curtis distances, coloured by
    group. With groups: PERMANOVA (999 permutations) with its pseudo-F and p,
    an effect size η² (and PERMANOVA's R²), dashed ellipses where about 95% of
    each group's points would fall, and PERMDISP, which says whether the
    groups also differ in spread (if they do, part of a PERMANOVA result can
    come from spread rather than position). "Tests (CSV)" has every number.
  - **Sparsity:** taxa detected per sample (rows) and in how many samples each
    taxon appears (columns).

  All of these are computed from your own table (counts or relative
  abundances), not from the log-transformed table the tools use. A phylum
  always has the same colour, in every figure and every dataset (the lab's
  palette by default; in the package, `palette="colorblind"` gives a
  colour-blind-safer set). A table that is already log-transformed (negative
  values) gets no composition figures. In these figures only, one phylum gets one bar: GTDB
  variants (`Bacillota_A_368345`, `Bacillota_C`) are shown as their base phylum (`Bacillota`), and
  an old and a new name of one phylum (Firmicutes and Bacillota) as the one your table uses more;
  the caption says when this happened. The analysis keeps the original names.

## How good are LOCATE's predictions?

LOCATE's results report **one training run**, which is what you can expect in
practice: the median correlation between measured and predicted metabolite
levels on held-out samples. The LOCATE paper's per-dataset figures show, for
each metabolite, the best of 16 runs. On two of the paper's public datasets
that made the median about 0.13 higher (FRANZOSA: 0.37 for one run vs 0.50
best-of-16; YACHIDA: 0.14 vs 0.28), so expect lower numbers here than in the
paper's figures. Details: `validation/locate/`.

## Try it without data

Use **Example** in the top menu: a 40-sample slice of the miMic authors'
example data. Its data check flags one real oddity: sample a498 has about
10 million reads, 90% of them from one genus.

## Citing

The results ZIP lists the papers for the methods used. They are also on the
**Methods** and **About** pages.
