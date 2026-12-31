"""Format displayed amounts without changing ledger precision."""


def money_text(amount, currency):
    whole, _, fraction = str(amount).partition(".")
    fraction = fraction.rstrip("0")
    number = f"{int(whole):,}".replace(",", " ")
    if fraction:
        if whole.startswith("-") and number == "0":
            number = "-0"
        number += "," + fraction.ljust(2, "0")
    return number + ("₽" if currency == "RUB" else f" {currency}" if currency else "")
