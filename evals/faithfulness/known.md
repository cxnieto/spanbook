Those 40 were written for cited-rag, true sentences and altered copies. They are not labels of a person over real
answers, so this says if a judge is worth calibrating, and does not calibrate it.

| Judge | Right | Kappa, 95% interval | True ones accepted | Altered ones rejected | No verdict |
|---|---:|---|---:|---:|---:|
| cited_rag_check | 35/40 | 0.75 (0.53 to 0.95) | 19/20 | 16/20 | 0 |
| judge_gemma3_4b | 36/40 | 0.80 (0.61 to 0.95) | 20/20 | 16/20 | 0 |
| judge_llama3.1_8b | 38/40 | 0.90 (0.75 to 1.00) | 18/20 | 20/20 | 0 |
| judge_phi4-mini | 38/40 | 0.90 (0.75 to 1.00) | 18/20 | 20/20 | 0 |

Altered claims rejected, by kind:

| Judge | entity | invented | number | opposite |
|---|---:|---:|---:|---:|
| cited_rag_check | 5/5 | 2/2 | 8/9 | 1/4 |
| judge_gemma3_4b | 4/5 | 2/2 | 8/9 | 2/4 |
| judge_llama3.1_8b | 5/5 | 2/2 | 9/9 | 4/4 |
| judge_phi4-mini | 5/5 | 2/2 | 9/9 | 4/4 |
