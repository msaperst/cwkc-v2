import pytest

from scraper.EmailParser import determine_source, EmailParser


# ---------- determine_source tests ----------

@pytest.mark.parametrize("email_from, form_title, expected", [
    ("Hillel at VT <lglforms-submissions@littlegreenlight.com>", "CWKC 2025 Donation Form", "vt-front"),
    ("Brody Jewish Center <lglforms-submissions@littlegreenlight.com>",
     "13th Annual Commonwealth Kiddush Cup Back-end Form", "uva-back"),
    ("someone@random.org", "frontend gift submission", "unknown-front"),
    ("Hillel at VT <lglforms-submissions@littlegreenlight.com>", "CWKC 2025 Back End Form (Virginia Tech)", "vt-back"),
    ("Brody Jewish Center <lglforms-submissions@littlegreenlight.com>",
     "13th Annual Commonwealth Kiddush Cup Front End Form", "uva-front"),
])
def test_determine_source(email_from, form_title, expected):
    """determine_source should return correct school + form_type combinations."""
    assert determine_source(email_from, form_title) == expected


# ---------- EmailParser.normalize tests ----------

@pytest.fixture
def parser():
    return EmailParser()


def test_basic_normalization(parser):
    """Normalizes a simple, typical donor email correctly."""
    email_data = {
        "I am a/an": "Alumni",
        "Name - First Name": "John",
        "Name - Last Name": "Doe",
        "Phone": "555-1234",
        "Total Amount": "$25.00",
        "Grad Year": "2010",
        "Is Recurring": "Yes",
        "Check all that apply": "Donor's first gift to Hillel at VT || Donor asking to match gift"
    }

    normalized = parser.normalize(email_data, source="vt-front")

    assert normalized["first name"] == "John"
    assert normalized["last name"] == "Doe"
    assert normalized["phone number"] == "555-1234"
    assert normalized["total amount"] == "25.0"
    assert normalized["graduation year"] == "2010"
    assert normalized["status"] == "Alumni"
    assert normalized["recurring payment"] == "true"
    assert normalized["first time giver"] == "true"
    assert normalized["work referral"] == "true"
    assert normalized["anonymous donation"] == "false"
    assert normalized["source"] == "vt-front"


def test_multi_status_mapping(parser):
    """Multiple raw statuses are normalized, deduplicated, and mapped to canonical form."""
    email_data = {
        "I am a/an": "Alum || Parent of an Alum || Parent of Alumni",
        "Name - First Name": "Becca",
        "Name - Last Name": "Goldberg",
        "Total Amount": "$50.00"
    }
    result = parser.normalize(email_data, source="uva-back")

    # Should unify to "Alumni, Parent of Alumni"
    assert result["status"] == "Alumni, Parent of Alumni"
    assert result["first name"] == "Becca"
    assert result["total amount"] == "50.0"
    assert result["source"] == "uva-back"


def test_anonymous_donation(parser):
    """Recognizes anonymous donation via check-all-that-apply."""
    email_data = {
        "I am a/an": "Community Member",
        "Name - First Name": "Anon",
        "Check all that apply": "Please don't list my name. I would like to remain anonymous.",
        "Total Amount": "100"
    }
    result = parser.normalize(email_data, source="vt-front")

    assert result["anonymous donation"] == "true"
    assert result["first time giver"] == "false"


def test_recurring_payment_back_end(parser):
    """Recognizes recurring payment via backend field."""
    email_data = {
        "Donor is a/an...": "Parent of Alumni",
        "Name - First Name": "Chris",
        "Is this a monthly gift?": "Yes",
        "Gift amount": "$10"
    }
    result = parser.normalize(email_data, source="uva-back")

    assert result["recurring payment"] == "true"
    assert result["total amount"] == "10.0"


def test_default_values_when_missing_fields(parser):
    """Fills in defaults when optional fields are missing."""
    email_data = {
        "Total Amount": "$0.00"
    }
    result = parser.normalize(email_data, source="unknown-front")

    # Defaults
    assert result["status"] == "Community Member"
    assert result["first name"] == ""
    assert result["recurring payment"] == "false"
    assert result["total amount"] == "0.0"


@pytest.mark.parametrize("answer, expected", [
    ("Yes", "true"),
    ("Yes! I'll go ahead and ask them", "true"),
    ("I'm not sure, can you look into it for me?", "false"),
    ("No", "false"),
    ("This does not apply to me", "false"),
    ("", "false"),
])
def test_work_referral_via_yes_field(parser, answer, expected):
    """Recognizes workplace matching fields."""
    email_data = {
        "I am a/an": "Alumni",
        "Total Amount": "$100",
        "Does your workplace match charitable giving?": answer
    }
    result = parser.normalize(email_data, source="vt-front")

    assert result["work referral"] == expected
    assert result["first time giver"] == "false"


def test_phone_number_generated_when_blank(parser):
    """Generates a valid 10-digit fallback phone number when phone is missing or blank."""
    email_data = {
        "I am a/an": "Alumni",
        "Name - First Name": "Sam",
        "Name - Last Name": "Smith",
        "Phone": "",  # <-- blank on purpose
        "Total Amount": "$10.00"
    }

    result = parser.normalize(email_data, source="vt-front")

    phone = result["phone number"]

    assert phone != ""  # Should not be empty
    assert phone.isdigit()  # Should be digits only
    assert len(phone) == 10  # Should be 10 digits


def test_total_amount_with_commas(parser):
    email_data = {
        "Total Amount": "$1,030.00",
        "I am a/an": "Alumni"
    }

    result = parser.normalize(email_data, source="vt-front")

    assert result["total amount"] == "1030.0"



@pytest.mark.parametrize("raw_affiliation,expected", [
    ("Family member of an Alum", "Family Member of Alumni"),
    ("Family member of Alumni", "Family Member of Alumni"),
    ("Family Member of Alumni", "Family Member of Alumni"),
    ("Other Student Relative", "Other Student Relative"),
])
def test_family_relatives_are_not_downgraded_to_community_member(
    parser, raw_affiliation, expected,
):
    result = parser.normalize({
        "I am a/an": raw_affiliation,
        "Name - First Name": "Example",
        "Name - Last Name": "Supporter",
        "Phone": "5550001234",
        "Total Amount": "$257.50",
    }, source="uva-front")
    assert result["status"] == expected
    assert result["status"] != "Community Member"
    assert result["graduation year"] == ""


def test_multi_affiliation_keeps_family_and_alumni_independently(parser):
    record = parser.normalize({
        "I am a/an": "Alum||Family member of an Alum||Current Parent",
        "Alumni Grad Year": "",
        "Related Grad Year": "2026",
        "Total Amount": "$25.00",
        "Phone": "5550001234",
    }, source="uva-front")
    assert record["status"] == "Alumni, Current Parent, Family Member of Alumni"
    # The related student's year does not prove donor Class-of-2026 eligibility.
    assert record["graduation year"] == ""



@pytest.mark.parametrize("relative", [
    "Family member of an Alum",
    "Other Student Relative",
])
def test_legacy_generic_year_cannot_prove_class_when_alum_is_also_relative(
    parser, relative,
):
    record = parser.normalize({
        "I am a/an": f"Alum||{relative}",
        "Grad Year": "2026",
        "Total Amount": "$10.00",
        "Phone": "5550001234",
    }, source="uva-front")
    assert "Alumni" in record["status"]
    assert record["graduation year"] == ""



@pytest.mark.parametrize("school,total,details,expected", [
    (
        "uva",
        "$257.50",
        "- Sponsor a program planned by our Hillel Jewish Leadership "
        "Institute students: $250.00",
        "257.5",
    ),
    ("vt", "$103.00", "Amount: $100.00", "103.0"),
])
def test_optional_processing_fee_counts_full_lgl_total(
    parser, school, total, details, expected,
):
    """Organizer decision: never subtract the optional 3% fee contribution.

    Amount - Details describes the underlying donation selection, while
    Total Amount is the full charged amount used for CWKC scoring.
    """
    parsed = {
        "Total Amount": total,
        "Amount - Details": details,
        "I am a/an": "Current Parent",
        "Is Recurring": "false",
    }
    row = parser.normalize(parsed, source=f"{school}-front")
    assert row["total amount"] == expected
