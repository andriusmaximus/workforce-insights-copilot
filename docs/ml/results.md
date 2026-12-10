# ML validation (synthetic data, aggregate metrics only)

Planted effects are large relative to noise: these are sanity checks, not real-world accuracy.

```json
{
  "clusters": {
    "k": 4,
    "n_tasks": 40,
    "silhouette_by_k": {
      "2": 0.5141,
      "3": 0.5347,
      "4": 0.5599,
      "5": 0.5294,
      "6": 0.4828,
      "7": 0.4565,
      "8": 0.4409
    },
    "seed_stability_ari": 1.0,
    "n_candidates": 12,
    "kmeans_vs_rule_agreement": 1.0,
    "ari_vs_archetypes": 1.0,
    "candidate_precision": 1.0,
    "candidate_recall": 1.0
  },
  "drift": {
    "planted_found": 3,
    "planted_total": 3,
    "false_positives": 0,
    "flag_delay_weeks": {
      "V004": 6,
      "V015": 4,
      "V020": 4
    },
    "decoys_flagged": [],
    "injected_drift": {
      "1%": {
        "detected": "0/6",
        "median_delay_weeks": null
      },
      "2%": {
        "detected": "4/6",
        "median_delay_weeks": 3.0
      },
      "3%": {
        "detected": "6/6",
        "median_delay_weeks": 1.5
      },
      "5%": {
        "detected": "6/6",
        "median_delay_weeks": 1.0
      }
    },
    "anomaly": {
      "flagged": 52,
      "precision": 1.0,
      "recall": 0.8667
    }
  },
  "forecast_backtest": {
    "origins": 6,
    "mape_model": 0.0568,
    "mape_naive": 0.074,
    "ratio_p10": 1.0081,
    "ratio_p90": 1.1094
  },
  "savings_monthly_usd": {
    "low": 182660.97,
    "base": 616207.44,
    "high": 1470763.15
  }
}
```
