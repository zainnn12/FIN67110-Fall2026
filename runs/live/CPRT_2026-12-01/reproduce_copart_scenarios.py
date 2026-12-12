"""Independent, offline reproduction of the saved CPRT scenario demo.
Inputs: FY2026 Form 10-K accession 0001193125-26-405731, saved
scenario_demo.json and probabilistic_assumptions.json at commit
346275b81ed01c15c9101b32c83b617916203972. Amounts in USD millions.
This reproduces the reported outputs; it does not run the team's desk.
"""
from random import Random
from statistics import median

net_income, depreciation, capex = 1484.270, 238.466, 337.363
shares, service_revenue, price = 956.860, 3969.520, 31.95
cash_flow = net_income + depreciation - capex
rng = Random(313)
draws = [(rng.triangular(.8, 1.2, 1.),
          rng.triangular(0., .03, .02),
          rng.triangular(.08, .12, .10)) for _ in range(5000)]
scenarios = [
    ('Base', 0., 0., 17.59),
    ('Fed raises rates', -.05 * cash_flow, .01, 14.93),
    ('More salvage vehicles, weaker bids', (1.10 * .88 - 1) * service_revenue * .20, 0., 17.27),
    ('ACV growth', 160 * .25 - 16, 0., 17.90),
]
print(f'Owner cash flow: {cash_flow:,.3f} million; shares: {shares:,.3f} million; close: ${price:.2f}')
for label, delta, shift, expected in scenarios:
    result = median((cash_flow + delta) * m * (1+g) / (r+shift-g) / shares for m,g,r in draws)
    assert round(result, 2) == expected, (label, result, expected)
    print(f'{label}: cash flow change {delta:+,.2f} million; median ${result:.2f} [PASS]')
print('All four medians reproduced.')
