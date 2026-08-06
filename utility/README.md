# Parameterized Backtest Optimization System

## Overview
This system performs extensive parameter optimization for a 3-mode trading strategy (PUMP, REVERSAL, BREAKOUT) on ETH/USDT 5m data, as requested in the user's specifications.

## Files in this directory

1. `parameterized_backtest.py` - Main optimization script implementing all three phases
2. `quick_test.py` - Simple test script to verify functionality (uses small data sample)
3. `quick_test_results.csv` - Results from the quick test
4. Various output files generated when running the full optimization

## How it works

The system implements the three-phase optimization process as requested:

### Phase 1: Individual Parameter Variations
Tests each parameter individually while keeping others at default values:
- **REVERSAL**: RSI threshold [30,35,40,45], volume filter types [A,B,C], strong candle condition [True/False], EMA10/EMA30 vs EMA20/EMA50 [True/False]
- **PUMP**: Volume threshold [1.5,1.8,2.0,2.2,2.5], RSI range [[50,65],[55,70],[60,75]], BB multiplier [2.0,2.5], EMA filters [True/False]
- **BREAKOUT**: Lookback period [15,20,25,30], volume threshold [1.2,1.5,1.8], RSI minimum [45,50,55]
- **Risk Management**: 5 predefined combinations (A through E)

### Phase 2: Combination Testing
Takes the top 3 variations from each parameter category (based on total return) and tests all combinations:
- REVERSAL combinations: ~3^4 = 81 combinations
- PUMP combinations: ~3^4 = 81 combinations  
- BREAKOUT combinations: ~3^3 = 27 combinations
- Total: ~189 combinations

### Phase 3: Multi-Objective Optimization
Evaluates the top 10 combinations from Phase 2 using a weighted score:
- Sharpe Ratio (weight 0.30)
- Profit Factor (weight 0.25)
- Return/Drawdown ratio (weight 0.20)
- Win Rate (weight 0.15)
- Number of Trades (weight 0.10)

## Output Files Generated
When running the full optimization, the system produces:

1. `backtest_otimizado_trades.csv` - Complete trade log for the best combination
2. `backtest_otimizado_summary.txt` - Textual summary with analysis and comparisons
3. `backtest_otimizado_ranking.csv` - Ranking of top 10 combinations
4. `backtest_otimizado_equity_curve.png` - Equity curve chart (requires matplotlib)
5. `backtest_otimizado_heatmap.png` - Parameter heatmap (requires matplotlib)
6. `phase1_individual_variations.csv` - All Phase 1 results
7. `phase2_combinations.csv` - All Phase 2 results

## Usage Instructions

### Quick Test (Recommended for verification)
```bash
python quick_test.py
```
This runs a fast test using a small data sample (5,000 rows) to verify the system works correctly. Completes in under a minute.

### Full Optimization
```bash
python parameterized_backtest.py
```
This runs the complete optimization using a 50,000 row sample (default) for reasonable speed.

**To use the full dataset**, modify line 8 in `parameterized_backtest.py`:
```python
def __init__(self, data_path='../dados_historicos/ETHUSDT_5m.csv', sample_size=None):
```
Setting `sample_size=None` will use all available data.

## Expected Performance
- With 50,000 row sample: ~1-2 minutes per backtest
- Full optimization (~400 backtests): ~8-16 hours
- With full dataset: Significantly longer (scales linearly with data size)

## Notes
1. The system defaults to using 50,000 rows for balance between accuracy and speed
2. For final production runs, consider using the full dataset or walk-forward validation
3. Generated PNG files require matplotlib; install with `pip install matplotlib` if needed
4. All file paths are relative to the Trader_bot project root directory