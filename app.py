from flask import Flask, render_template, request
from datetime import date
import math

from pension_models import (
    PersonConfig,
    CapitalAccount,
    DefinedBenefitPension,
    estimate_itp2_annual_pension_at_65,
    estimate_itpk_future_capital,
)

from simulator import (
    max_sustainable_net_withdrawal,
    earliest_retirement_age,
    simulate_yearly_breakdown,
    compute_heatmap,
)

app = Flask(__name__)


def suggest_tax_rates(work_gross_income: float):
    """
    Meget groft bud på effektive skattesatser baseret på årlig løn.
    Returnerer (pension_sats, løn_sats) som fraktioner (0.30 = 30%).
    """
    if work_gross_income <= 500_000:
        pension_rate = 0.22
        work_rate = 0.27
    elif work_gross_income <= 900_000:
        pension_rate = 0.25
        work_rate = 0.34
    else:
        pension_rate = 0.30
        work_rate = 0.49
    return pension_rate, work_rate


from flask import Flask, render_template, request
from datetime import date
import math

from pension_models import (
    PersonConfig,
    CapitalAccount,
    DefinedBenefitPension,
    estimate_itp2_annual_pension_at_65,
    estimate_itpk_future_capital,
)

from simulator import (
    max_sustainable_net_withdrawal,
    earliest_retirement_age,
    simulate_yearly_breakdown,
    compute_heatmap,
)

app = Flask(__name__)


def suggest_tax_rates(work_gross_income: float):
    """
    Groft bud på effektive skattesatser baseret på årlig løn.
    Returnerer (pension_sats, løn_sats) som fraktioner (0.30 = 30%).
    """
    if work_gross_income <= 500_000:
        pension_rate = 0.22
        work_rate = 0.27
    elif work_gross_income <= 900_000:
        pension_rate = 0.25
        work_rate = 0.34
    else:
        pension_rate = 0.30
        work_rate = 0.49
    return pension_rate, work_rate


def build_setup_from_form(form):
    def get_float(name, default):
        value = form.get(name, "").strip()
        if value == "":
            return float(default)
        return float(value)

    def get_str(name, default):
        value = form.get(name, "").strip()
        return value if value else default

    # --- Grunddata (alder) ---
    birth_str = form.get("birthdate", "").strip()
    if birth_str:
        try:
            birthdate = date.fromisoformat(birth_str)
            today = date.today()
            age_days = (today - birthdate).days
            current_age = age_days / 365.25
        except ValueError:
            current_age = get_float("current_age", 50)
    else:
        current_age = get_float("current_age", 50)

    horizon_age = get_float("horizon_age", 95)

    # Løn først – bruges til skatteforslag
    work_gross_income = get_float("work_gross_income", 600_000)

    # Rå skattefelter
    income_tax_rate_pension_raw = form.get("income_tax_rate_pension", "").strip()
    income_tax_rate_work_raw = form.get("income_tax_rate_work", "").strip()

    if income_tax_rate_pension_raw == "":
        income_tax_rate_pension = 0.30
    else:
        income_tax_rate_pension = float(income_tax_rate_pension_raw) / 100.0

    if income_tax_rate_work_raw == "":
        income_tax_rate_work = 0.35
    else:
        income_tax_rate_work = float(income_tax_rate_work_raw) / 100.0

    # Overstyr med forslag hvis felterne var tomme
    pension_suggest, work_suggest = suggest_tax_rates(work_gross_income)
    if income_tax_rate_pension_raw == "":
        income_tax_rate_pension = pension_suggest
    if income_tax_rate_work_raw == "":
        income_tax_rate_work = work_suggest

    # Læs endelig i %-felterne (brug nuværende som default)
    income_tax_rate_pension = get_float(
        "income_tax_rate_pension", income_tax_rate_pension * 100
    ) / 100.0
    income_tax_rate_work = get_float(
        "income_tax_rate_work", income_tax_rate_work * 100
    ) / 100.0

    work_gross_income = get_float("work_gross_income", work_gross_income)

    # ITP2 / offentlig
    itp2_years = get_float("itp2_years", 20)
    itp2_pension_annual_input = get_float("itp2_pension_annual", 0)
    public_pension_annual = get_float("public_pension_annual", 180_000)

    itp2_start_age = get_float("itp2_start_age", 0)
    itp2_monthly = get_float("itp2_monthly", 0)
    itp2_term_years = get_float("itp2_term_years", 0)

    itp2_use_retire_age = form.get("itp2_use_retire_age") == "on"

    # Kapital
    isk_balance = get_float("isk_balance", 0)
    private_pension_balance = get_float("private_pension_balance", 0)
    itpk_balance_override = get_float("itpk_balance_override", 0)

    # Valuta + engangsbeløb
    private_currency = get_str("private_currency", "SEK")
    dkk_to_sek = get_float("dkk_to_sek", 1.55)
    private_lump_amount = get_float("private_lump_amount", 0.0)
    private_lump_age = get_float("private_lump_age", 65.0)

    # Antagelser
    annual_return = get_float("annual_return", 4) / 100.0
    salary_growth_percent = get_float("salary_growth", 2)
    salary_growth_decimal = salary_growth_percent / 100.0

    # Reduceret forbrug
    reduce_70 = get_float("reduce_70", 0)
    reduce_75 = get_float("reduce_75", 0)
    reduce_80 = get_float("reduce_80", 0)

    # Scenarie (bruges også til ITPK)
    retire_age = get_float("retire_age", 65)

    # Konverter DKK → SEK hvis relevant
    if private_currency == "DKK":
        private_pension_balance *= dkk_to_sek
        private_lump_amount *= dkk_to_sek

    # --- Personkonfiguration ---
    person = PersonConfig(
        current_age=current_age,
        horizon_age=horizon_age,
        income_tax_rate_pension=income_tax_rate_pension,
        income_tax_rate_work=income_tax_rate_work,
        work_gross_income=work_gross_income,
        itp2_years_in_plan=itp2_years,
        itp2_has_full_30_years=False,
        salary_growth=salary_growth_percent,  # gemt som procent
        reduce_70=reduce_70,
        reduce_75=reduce_75,
        reduce_80=reduce_80,
        private_lump_age=private_lump_age,
        private_lump_amount=private_lump_amount,
    )
    person.itp2_align_with_retire = itp2_use_retire_age

    # --- ITP2: fleksibel model ---
    if itp2_monthly > 0 and itp2_start_age > 0 and itp2_term_years > 0:
        itp2_annual = itp2_monthly * 12
        start_age = itp2_start_age
        end_age = itp2_start_age + itp2_term_years
    else:
        if itp2_pension_annual_input > 0:
            itp2_annual = itp2_pension_annual_input
        else:
            itp2_annual = estimate_itp2_annual_pension_at_65(
                slutlon_arlig=work_gross_income,
                years_in_itp2_at_65=itp2_years,
            )
        start_age = 65.0
        end_age = start_age + 10.0

    itp2 = DefinedBenefitPension(
        name="ITP2",
        annual_amount_at_start=itp2_annual,
        start_age=start_age,
        end_age=end_age,
        indexation=0.0,
    )

    offentlig = DefinedBenefitPension(
        name="Allmän pension",
        annual_amount_at_start=public_pension_annual,
        start_age=65.0,
        end_age=120.0,
        indexation=0.0,
    )

    # --- Kapital-konti ---
    isk = CapitalAccount(
        name="ISK/aktier",
        balance_now=isk_balance,
        annual_return=annual_return,
        annual_contribution=0.0,
        contrib_stop_age=current_age,
        tax_on_withdrawal=0.0,
        priority=1,
    )
    isk.withdraw_start_age = current_age
    isk.withdraw_end_age = horizon_age

    capital_accounts = [isk]

    # Privat pension – kun hvis der enten er saldo eller et fremtidigt engangsbeløb
    privat_pension = None
    if private_pension_balance > 0 or private_lump_amount > 0:
        privat_pension = CapitalAccount(
            name="Privat pension",
            balance_now=private_pension_balance,
            annual_return=annual_return,
            annual_contribution=0.0,
            contrib_stop_age=65.0,
            tax_on_withdrawal=0.30,
            priority=0,
        )
        privat_pension.withdraw_start_age = 65.0
        privat_pension.withdraw_end_age = privat_pension.withdraw_start_age + 10.0
        capital_accounts.append(privat_pension)

    # ITPK
    if itpk_balance_override > 0:
        itpk_capital = itpk_balance_override
    else:
        itpk_capital = estimate_itpk_future_capital(
            current_age=current_age,
            retire_age=65.0,
            current_salary=work_gross_income,
            annual_salary_growth=salary_growth_decimal,
            annual_return=annual_return,
            contribution_rate=0.02,
        )

    years_until_65 = 65.0 - retire_age
    itpk_years = max(1.0, min(10.0, years_until_65))
    itpk_annual_amount = itpk_capital / itpk_years

    itpk_pension = DefinedBenefitPension(
        name="ITPK",
        annual_amount_at_start=itpk_annual_amount,
        start_age=retire_age,
        end_age=retire_age + itpk_years,
        indexation=0.0,
    )

    pensions = [itp2, offentlig, itpk_pension]

    return person, capital_accounts, pensions


@app.route("/", methods=["GET", "POST"])
def index():
    # Kun neutrale/ikke-personlige defaults til UI
    form_defaults = {
        "birthdate": "",
        "current_age": "",
        "horizon_age": 95,
        "income_tax_rate_pension": 30,  # vises i %
        "income_tax_rate_work": 35,      # vises i %
        "work_gross_income": "",
        "itp2_years": "",
        "itp2_pension_annual": "",
        "itp2_start_age": "",
        "itp2_term_years": "",
        "itp2_monthly": "",
        "public_pension_annual": "",
        "isk_balance": "",
        "private_pension_balance": "",
        "itpk_balance_override": "",
        "annual_return": "",
        "salary_growth": "",
        "retire_age": "",
        "target_net_month": "",
        "private_currency": "SEK",
        "dkk_to_sek": 1.55,
        "private_lump_amount": "",
        "private_lump_age": "",
        "reduce_70": "",
        "reduce_75": "",
        "reduce_80": "",
        "itp2_use_retire_age": "",  # checkbox
    }

    if request.method == "POST":
        person, capital_accounts, pensions = build_setup_from_form(request.form)

        retire_age = float(request.form.get("retire_age", person.current_age))
        target_net_month = float(request.form.get("target_net_month", 0) or 0)
        target_net_year = target_net_month * 12

        max_net_year = max_sustainable_net_withdrawal(
            person,
            retirement_age=retire_age,
            capital_accounts=capital_accounts,
            pensions=pensions,
            lower_guess=0.0,
            upper_guess=2_000_000.0,
            tolerance=500.0,
        )

        earliest = earliest_retirement_age(
            person,
            target_net_withdrawal_per_year=target_net_year,
            capital_accounts=capital_accounts,
            pensions=pensions,
            min_age=person.current_age,
            max_age=70.0,
            step=0.5,
        )
        earliest_display = round(earliest) if earliest is not None else None

        yearly = simulate_yearly_breakdown(
            person=person,
            retirement_age=retire_age,
            target_net_withdrawal_per_year=target_net_year,
            capital_accounts=capital_accounts,
            pensions=pensions,
        )

        chart_data = {
            "ages": [row["age"] for row in yearly],
            "capital": [row["capital_end_of_year"] for row in yearly],
            "isk": [row["isk_balance"] for row in yearly],
        }

        income_chart_data = {
            "ages": [row["age"] for row in yearly],
            "gross_income": [row["gross_income"] for row in yearly],
            "itp2": [row["itp2"] for row in yearly],
            "public_pension": [row["public_pension"] for row in yearly],
            "itpk": [row["itpk"] for row in yearly],
            "private_pension": [row["private_pension_withdraw"] for row in yearly],
            "capital_withdraw": [row["capital_net_withdraw"] for row in yearly],
        }

        min_heat_age = math.ceil(person.current_age)
        heatmap_data = compute_heatmap(
            person=person,
            base_capital_accounts=capital_accounts,
            base_pensions=pensions,
            min_retire_age=min_heat_age,
            max_retire_age=70,
            min_net_month=40_000,
            max_net_month=70_000,
            net_step=5_000,
        )

        # Kurve – max netto/md vs pensionsalder
        max_curve_ages = list(range(min_heat_age, 71))
        max_curve_month = []
        for age in max_curve_ages:
            max_year_for_age = max_sustainable_net_withdrawal(
                person,
                retirement_age=float(age),
                capital_accounts=capital_accounts,
                pensions=pensions,
                lower_guess=0.0,
                upper_guess=2_000_000.0,
                tolerance=500.0,
            )
            max_curve_month.append(round(max_year_for_age / 12.0))

        max_curve_data = {
            "ages": max_curve_ages,
            "max_net_month": max_curve_month,
        }

        results = {
            "retire_age": retire_age,
            "max_net_year": round(max_net_year),
            "max_net_month": round(max_net_year / 12) if max_net_year > 0 else 0,
            "target_net_month": target_net_month,
            "earliest_age": earliest_display,
            "yearly_breakdown": yearly,
            "chart_data": chart_data,
            "income_chart_data": income_chart_data,
            "heatmap_data": heatmap_data,
            "max_curve_data": max_curve_data,
        }

        form = {k: request.form.get(k, v) for k, v in form_defaults.items()}
        form["current_age"] = f"{person.current_age:.1f}"
        form["birthdate"] = request.form.get("birthdate", form_defaults["birthdate"])
        form["itp2_use_retire_age"] = "on" if request.form.get("itp2_use_retire_age") else ""

        return render_template("index.html", form=form, results=results)

    # GET
    return render_template("index.html", form=form_defaults, results=None)


if __name__ == "__main__":
    app.run(debug=True)
