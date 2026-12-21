"""MXIK (IKPU) codes for the fiscal receipt of every sale (checked on tasnif.soliq.uz 2026-12-21).

Every paid order sends one receipt line per item to the payment service, each with its MXIK
code and package (unit) code, so Atmos prints the receipt the tax office expects. A product
uses its own code when the admin set one, else the code of its kind. Merch (physical) has no
agreed code yet, so it cannot be sold until the admin gives each such product its code; the
delivery fee needs its own code in the settings (`delivery_mxik_code`).

Store plans are billed through their recurring price at the payment service, which sends the
main code 10305008002 (access to software and content) for them.
"""

# 17-digit code -> package code ("xizmat (marta)" where the code has it).
KNOWN = {
    "10305008002000000": "1514296",  # main: access to software (widgets, plans)
    "10305008003000000": "1545646",  # licence to use software
    "10305001001000000": "1504169",  # building software / sites
    "10399006001000000": "1630461",  # web and graphic design (unit: xizmat so'm)
    "10399002001000000": "1545637",  # teaching IT, also online (courses)
    "10399001001000000": "1501338",  # other IT services (prompt PDFs, downloads)
}

KIND_DEFAULT: dict[str, str | None] = {
    "digital": "10399001001000000",
    "course": "10399002001000000",
    "physical": None,
}


class MxikError(ValueError):
    pass


def full_code(raw: str | None) -> str | None:
    """17 digits from what the admin typed (11 digits get 000000); None when empty."""
    if raw is None:
        return None
    code = "".join(str(raw).split())
    if not code:
        return None
    if not code.isdigit() or len(code) not in (11, 17):
        raise MxikError("MXIK kod 11 yoki 17 raqam bölişi kerak")
    return code + "000000" if len(code) == 11 else code


def checked(raw: str | None, package: str | None) -> tuple[str | None, str | None]:
    """(code, package) to store; (None, None) when no code. A code we have not checked needs
    its package code from tasnif.soliq.uz."""
    code = full_code(raw)
    if code is None:
        return None, None
    pkg = "".join(str(package or "").split())
    if pkg:
        if not pkg.isdigit() or len(pkg) > 20:
            raise MxikError("Qadoq (ölçov birligi) kodi faqat raqamlardan iborat")
        return code, pkg
    if code not in KNOWN:
        raise MxikError("Bu MXIK uçun tasnif.soliq.uz dan qadoq kodini ham kiriting")
    return code, KNOWN[code]


def for_product(product) -> tuple[str, str] | None:
    """The code a sale of this product carries, or None when it may not be sold."""
    if product.mxik_code:
        return product.mxik_code, product.package_code or KNOWN.get(product.mxik_code, "")
    code = KIND_DEFAULT.get(product.kind)
    return (code, KNOWN[code]) if code else None
