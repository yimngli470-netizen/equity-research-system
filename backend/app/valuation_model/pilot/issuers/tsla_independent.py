"""Tesla standalone fundamental paths. No market, House or analyst input."""
from datetime import date
from decimal import Decimal as D

from app.forecast.model import _add_months

SOURCES = {
    "September 10-Q, financials and notes 2, 8, 9 and liquidity":
        "https://www.sec.gov/Archives/edgar/data/1318605/000162828026066775/tsla-20260930.htm",
    "First quarter volumes": "https://ir.tesla.com/press-release/tesla-first-quarter-2026-production-deliveries-and-deployments",
    "Second quarter volumes": "https://ir.tesla.com/press-release/tesla-second-quarter-2026-production-deliveries-and-deployments",
    "Quarterly sales": "https://assets-ir.tesla.com/tesla-contents/IR/TSLA-Q3-2026-Update.pdf",
    "Q3 production, deliveries and deployments":
        "https://ir.tesla.com/press-release/tesla-third-quarter-2026-production-deliveries-and-deployments",
    "December 7 termination of merger discussions":
        "https://www.sec.gov/Archives/edgar/data/1318605/000162828026077532/tsla-20261207.htm",
}
# FY26 Q4. Annual growth rates apply to like-quarter external volumes.
# After 2029, volume growth fades to 3% by FY36. No internal fleet sales.
DEMAND = {
    # Q4 external cars, GWh, auto growth, storage growth, auto ASP drift,
    # FY29 car gross, energy gross, services gross, consolidated overhead.
    "bear": (420000, 13, (-4, 0, 3), (10, 8, 7), -3, 15, 23, 12, 14),
    "base": (475000, 15, (6, 8, 8), (25, 22, 18), -1, 20, 28, 16, 13),
    "bull": (505000, 17, (14, 16, 14), (36, 30, 25), 0, 23, 31, 19, 12),
}
# Year-end fleet in thousands. Values are scenarios, not authorization forecasts.
FLEET = {
    "failure": [0]*11,
    "delayed": [0, 0, 10, 60, 150, 300, 550, 800, 1050, 1250, 1400],
    "scale": [0, 25, 160, 600, 1200, 2000, 3000, 4000, 5000, 5700, 6200],
}


def _frac(x):
    return D(x)/100


def _volume(series, growth, y, i):
    g = D(growth[min(2, y-1)])
    if y > 3:
        g += (3-g)*(y-3)/7
    return series[i-4]*(1+g/100)


def _case(case, fleet, *, delay=0, overrun=0, shares=3541, mileage=None, extra_spend=0):
    units, gwh, auto, energy, price, vehicle_gm, storage_gm, service_gm, opex = DEMAND[case]
    # Q3 mix-adjusted external sales proxy includes software and the impact of lease mix.
    asp, kwh = D(20094)/486532, D(2881)/D("13.7")
    cars = list(map(D, (358023, 480126, 486532, units)))
    storage = list(map(D, ("8.8", "13.5", "13.7", gwh)))
    miles = mileage if mileage is not None else (56000 if fleet == "scale" else 42000)
    fare = D(".98") if fleet == "scale" else D(".93")
    cash_cost = D(".49") if fleet == "scale" else D(".55")
    unit_capital = 30000*(1+_frac(overrun))
    rows, opening = [], D(0)
    previous_sales = list(map(D, (24901, 22387, 28236, 28046)))
    for i in range(41):
        end = _add_months(date(2026, 12, 31), 3*i)
        y = end.year-2026
        j = 3+i
        if i:
            cars.append(_volume(cars, auto, y, j))
            storage.append(_volume(storage, energy, y, j))
        n, volume = cars[j], storage[j]
        fade = D(min(y, 3))/3
        car_revenue = n*asp*(1+_frac(price))**min(y, 3)
        gross = D(3524)/20094
        car_gp = car_revenue*(gross+(_frac(vehicle_gm)-gross)*fade)
        lease = D(353)
        credits = max(D(0), D(113)*(1-D(y)/4))
        power = volume*kwh*D(".95")**min(5, y)
        power_gp = power*(D(954)/2881*(1-fade)+_frac(storage_gm)*fade)
        service = D(4605)*(1+_frac({"bear": 4, "base": 10, "bull": 14}[case]))**min(3, y)
        service *= D("1.05")**max(0, y-3)
        service_gp = service*(D(734)/4605*(1-fade)+_frac(service_gm)*fade)
        core = car_revenue+lease+credits+power+service
        # Q3 reported R&D plus SG&A include stock pay and committed development.
        overhead = core*(D(4776)/28046*(1-fade)+_frac(opex)*fade)
        core_profit = car_gp+169+credits+power_gp+service_gp-overhead
        # A company-owned vehicle has a five-year replacement cycle. Charging,
        # empty miles, support, maintenance and insurance are cost per paid mile.
        year = max(0, y-delay)
        closing = D(FLEET[fleet][year])
        if year:
            closing += (D(FLEET[fleet][year-1])-closing)*(4-end.month//3)/4
        active = (opening+closing)/2
        paid = active*miles/4000  # million paid miles per quarter
        rides = paid*fare
        fleet_da = active*unit_capital/20000
        fleet_spend = (closing-opening)*unit_capital/1000+fleet_da
        fleet_profit = paid*(fare-cash_cost)-fleet_da-active*D(".25")
        # $1k/year lost core contribution per network vehicle, charged once.
        revenue, ebit = core+rides, core_profit+fleet_profit
        prior = previous_sales[-4]
        wc = (revenue-prior)*D(".04")  # change in trailing four-quarter revenue
        previous_sales.append(revenue)
        dep = core*D(".064")+fleet_da
        # The FY26 guide exceeds $20B and nine-month spending was $13.014B.
        # Core budgets retain common AI investment even with zero fleet sales.
        floor = [7500, 4500, 4250, 3750][min(y, 3)] if y <= 3 else 0
        core_capex = max(D(floor), core*(D(".075")+D(".02")*max(0, 5-y)/5))
        capex = core_capex*(1+_frac(extra_spend))+fleet_spend
        rows.append(dict(end=str(end), revenue=revenue, ebit=ebit, tax=max(D(0), ebit)*D(".21"),
                         da=dep, capex=capex, wc=wc, other=0, metrics={
                             "External vehicles, last quarter": n, "Storage GWh, last quarter": volume,
                             "Vehicle sales $m": car_revenue, "Energy $m": power, "Services $m": service,
                             "Core EBIT $m": core_profit, "Active fleet at end, thousands": closing,
                             "Network revenue $m": rides, "Network EBIT $m": fleet_profit,
                             "Network capex $m": fleet_spend, "Shared R&D and SG&A $m": overhead}))
        opening = closing
    final = rows[-4:]
    # No capitalisation of the final quarter alone. Preserve unit economics
    # under a profit ceiling for the network and growth-funded replacement.
    core_margin = _frac({"bear": 6, "base": 10, "bull": 13}[case])
    network = sum(r["metrics"]["Network revenue $m"] for r in final)
    net_profit = sum(r["metrics"]["Network EBIT $m"] for r in final)
    total = sum(r["revenue"] for r in final)
    mature = ((total-network)*core_margin + min(network*D(".28"), net_profit))/total
    # Explicitly bridge the fleet ramp to mature replacement economics over
    # three years. A vehicle still in service produces no new external sale.
    last_margin = sum(r["ebit"] for r in final)/total
    invested = sum(r["capex"]-r["da"]+r["wc"] for r in final)/total
    growth = total/sum(r["revenue"] for r in rows[-8:-4])-1
    for i in range(1, 4):
        f = D(i)/3
        total *= 1+growth*(1-f)+D(".03")*f
        ebit = total*(last_margin*(1-f)+mature*f)
        net = total*invested*(1-f)+ebit*D(".79")*D(".03")/D(".18")*f
        dep = total*D(".065")
        rows.append(dict(end=f"{2036+i}-12-31", revenue=total, ebit=ebit, tax=ebit*D(".21"),
                         da=dep, capex=dep+net, other=0, wc=0))
    leg = dict(name="Tesla including incremental paid fleet", anchor="2026-09-30",
               cash=45447-12000, debt=1387+8136+546+54, other=2865+962,
               shares=shares, facility=8000, annual_service=D(9523)*D(".04")*D(".79"),
               rate=D(".12"), growth=D(".03"), roic=D(".18"), tax=D(".21"),
               margin=mature, rows=rows, quarter_count=41)
    return dict(legs=[leg], assumptions={
        "Q4 external deliveries / storage GWh": f"{units:,} / {gwh}",
        "Auto volume growth FY27–29": " / ".join(f"{g}%" for g in auto),
        "Energy growth FY27–29": " / ".join(f"{g}%" for g in energy),
        "Annual car price change FY27–29": f"{price}%",
        "FY29 car / energy / service gross margins": f"{vehicle_gm}% / {storage_gm}% / {service_gm}%",
        "FY29 R&D and administration / core sales": f"{opex}%",
        "Fleet deployment": fleet,
        "Paid miles per vehicle annually": f"{miles:,}" if fleet != "failure" else "None",
        "Fare / cash cost per paid mile": f"${fare} / ${cash_cost}" if fleet != "failure" else "—",
        "Core terminal EBIT margin": f"{core_margin:.1%}",
        "Fleet capital per car": f"${unit_capital:,.0f}", "Delay in years": str(delay),
        "Core investment overrun": f"{extra_spend}%",
    })


def build():
    return dict(ticker="TSLA", sources=SOURCES, notes=[
        "The September filing reports $20.094B vehicle sales, $353M leases, $113M credits, "
        "$2.881B energy and $4.605B services. Gross profit of $5.494B less $4.776B expenses "
        "produced $718M operating profit. Equity pay of $1.165B is embedded in costs. "
        "The 486,532 deliveries and 13.7 GWh imply blended revenue per unit. The car ratio "
        "includes assistance software, lease mix and prior deferrals. Energy includes generation.",
        "The first three quarters use reported units. Q4 is estimated. Price pressure and cheaper storage offset volume. "
        "The base requires manufacturing savings and fixed cost absorption as R&D scales. "
        "Regulatory credits fade out. Customer and inventory capital absorbs 4% of incremental sales. "
        "D&A approximates the nine-month run rate. Capex includes at least $7.5B in Q4 versus "
        "$13.014B through September and guidance above $20B for FY26.",
        "Delayed, failure and scale are conditional paths. No objective probability is assumed. "
        "Only external vehicles are sales. The fleet pays for its own cars and replacement over five years. "
        "Per-mile costs include insurance, energy, support and unoccupied mileage. Each active vehicle "
        "also costs $1,000 of displaced annual core profit. Failure retains R&D and core AI capex. "
        "From 2037 through 2039 growth and net investment transition to maturity. Fleet EBIT at maturity is capped at 28%. Optimus has no incremental value here.",
        "We keep $12B operating liquidity, add the filed $2.865B SpaceX holding and $962M digital assets, "
        "and deduct debt, finance leases and minority claims once. The model allows the $8B five-year "
        "revolver as a capacity illustration subject to renewal, excluding short-term and conditional lines. "
        "Funding beyond available resources requires additional capital. No merger value is included.",
        "Q3 basic and diluted EPS used 3,240M and 3,541M shares versus 3,953M legal shares. "
        "Conditional awards make the legal count a denominator stress only. No additional grant is "
        "stacked on that count. The 12% operating rate approximates 5.02% plus 1.5 times 4.62%. "
        "18% mature incremental return assumes a capital-intensive franchise with some software economics.",
        "Test quarterly external deliveries, selling price, storage margins, fleet capex, audited paid "
        "utilization and support cost. A pilot launch alone cannot validate the paid-mile economics."
    ], cases={"bear": _case("bear", "failure"), "base": _case("base", "delayed"),
              "bull": _case("bull", "scale")}, stresses={
        "Core only, retain development": _case("base", "failure"),
        "Scaled network on base core": _case("base", "scale"),
        "Delay two years and fleet capex +25%": _case("base", "delayed", delay=2, overrun=25),
        "Scaled network at 30,000 paid miles": _case("base", "scale", mileage=30000),
        "Legal count instead of EPS proxy": _case("base", "delayed", shares=3953),
        "Core capex +15%": _case("base", "delayed", extra_spend=15),
    })
