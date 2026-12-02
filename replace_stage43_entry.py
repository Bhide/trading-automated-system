
from pathlib import Path
import shutil

path = Path("niftybot_stage4/paper_engine.py")
lines = path.read_text().splitlines(keepends=True)

start = None
end = None

for i, line in enumerate(lines):
    stripped = line.replace("\u00a0", " ").strip()

    if stripped.startswith("entry_slippage ="):
        start = i

    if start is not None and stripped.startswith(
        "debit = entry_price * quantity"
    ):
        end = i
        break

if start is None or end is None:
    raise SystemExit(
        "ERROR: Entry calculation block not found. No changes made."
    )

# Confirm the expected original calculation exists.
block = "".join(lines[start:end + 1])
normalised = block.replace("\u00a0", " ")

if "estimated_round_trip_brokerage" not in normalised:
    raise SystemExit(
        "ERROR: Unexpected entry calculation. No changes made."
    )

if "self.cfg.brokerage_per_order" not in normalised:
    raise SystemExit(
        "ERROR: Brokerage calculation not found. No changes made."
    )

new_block = '''        entry_slippage = (entry_price - reference_entry) * quantity

        buy_charges = calculate_option_order_charges(
            price=entry_price,
            quantity=quantity,
            side="BUY",
            rates=self.charge_rates,
        )

        estimated_sell_charges = calculate_option_order_charges(
            price=stop_price,
            quantity=quantity,
            side="SELL",
            rates=self.charge_rates,
        )

        estimated_risk = (
            (entry_price - stop_price) * quantity
            + buy_charges["total_charges"]
            + estimated_sell_charges["total_charges"]
        )

        if estimated_risk > self.cfg.max_risk_per_trade:
            self._reject(
                "Estimated trade risk exceeds the per-trade limit",
                {"estimated_risk": estimated_risk},
            )

        debit = (
            entry_price * quantity
            + buy_charges["total_charges"]
        )
'''

backup = path.with_name("paper_engine.py.stage43_backup")

if backup.exists():
    raise SystemExit(
        f"ERROR: Backup already exists: {backup}. "
        "No changes made. Check the backup before proceeding."
    )

shutil.copy2(path, backup)

lines[start:end + 1] = [new_block]

path.write_text("".join(lines))

print("SUCCESS: Entry calculation block replaced.")
print(f"Backup: {backup}")

from pathlib import Path
import shutil

path = Path("niftybot_stage4/paper_engine.py")

old = '''        entry_slippage = (entry_price - reference_entry) * quantity
        estimated_round_trip_brokerage = 2 * self.cfg.brokerage_per_order
        estimated_risk = (
            (entry_price - stop_price) * quantity
            + estimated_round_trip_brokerage
        )
        if estimated_risk > self.cfg.max_risk_per_trade:
            self._reject(
                "Estimated trade risk exceeds the per-trade limit",
                {"estimated_risk": estimated_risk},
            )
        debit = entry_price * quantity + self.cfg.brokerage_per_order
'''

new = '''        entry_slippage = (entry_price - reference_entry) * quantity

        buy_charges = calculate_option_order_charges(
            price=entry_price,
            quantity=quantity,
            side="BUY",
            rates=self.charge_rates,
        )

        estimated_sell_charges = calculate_option_order_charges(
            price=stop_price,
            quantity=quantity,
            side="SELL",
            rates=self.charge_rates,
        )

        estimated_risk = (
            (entry_price - stop_price) * quantity
            + buy_charges["total_charges"]
            + estimated_sell_charges["total_charges"]
        )

        if estimated_risk > self.cfg.max_risk_per_trade:
            self._reject(
                "Estimated trade risk exceeds the per-trade limit",
                {"estimated_risk": estimated_risk},
            )

        debit = (
            entry_price * quantity
            + buy_charges["total_charges"]
        )
'''

source = path.read_text()

if old not in source:
    raise SystemExit(
        "ERROR: Exact original block not found. "
        "No changes made."
    )

backup = path.with_suffix(".py.stage43_backup")
shutil.copy2(path, backup)

path.write_text(source.replace(old, new, 1))

print("SUCCESS: Entry charge block replaced.")
print(f"Backup created: {backup}")

