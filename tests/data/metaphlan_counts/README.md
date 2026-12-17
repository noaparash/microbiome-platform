# A real MetaPhlAn read-count file (public sample)

Sample ERR5532537 (European Nucleotide Archive; American Gut Project, a public gut metagenome), profiled on
peptibase9 on 25.11.2026 with MetaPhlAn 4 (`mpa_vJun23_CHOCOPhlAnSGB_202307`). The files are as the pipeline
wrote them, unchanged except for one thing: in the command-line comment (line 2) of `ERR5532537_readstats.txt`
the server's folder paths are replaced by `<server path removed>`. Every other byte is as written.

| File | What it is |
|---|---|
| `ERR5532537_final_counts.txt` | the estimated reads per clade, clades as rows (`clade_name`, sample) |
| `ERR5532537_readstats.txt` | the single-sample profile from `metaphlan -t rel_ab_w_read_stats` (relative abundance, coverage, estimated reads) |
| `ERR5532537_final.txt` | the percentages of the same sample (relative abundance, same clades) |
| `ERR5532537_reads_summary.csv` | reads processed (1,324,736) and estimated reads mapped to known clades (816,172) |

Used by `tests/test_metaphlan.py` to confirm the read-count form (`metaphlan.COUNTS_VALIDATED`).
