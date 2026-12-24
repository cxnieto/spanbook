<!-- python evals/simulate.py --write -->
Assumes a base pass rate of 80%, independent answers, and a judge that recognizes 90% of the good answers and 80% of
the bad ones. Real runs of two prompts tend to agree more than this, which makes a drop easier to see.

## Does the gate see a real drop?

| Cases | Real drop | Fails the build, exact rules | Fails the build, that judge |
|---:|---:|---:|---:|
| 100 | 0 points | 5% | 4% |
| 100 | 8 points | 33% | 16% |
| 100 | 16 points | 77% | 47% |
| 200 | 0 points | 3% | 4% |
| 200 | 8 points | 53% | 31% |
| 200 | 16 points | 97% | 74% |
| 300 | 0 points | 4% | 4% |
| 300 | 8 points | 69% | 44% |
| 300 | 16 points | 100% | 91% |

## Several candidates at once

| Equal candidates | One looks different, no correction | With Holm |
|---:|---:|---:|
| 1 | 5.6% | 5.6% |
| 3 | 8.4% | 1.6% |
| 5 | 14.8% | 2.4% |

## Correcting the judge with 200 labels

| Real pass rate | Judge says, on average | Corrected, on average | The 95% interval has the real one |
|---:|---:|---:|---:|
| 50% | 54.6% | 49.0% | 92% |
| 70% | 68.8% | 69.6% | 95% |
| 90% | 82.8% | 89.5% | 98% |
