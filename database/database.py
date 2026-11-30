
import json
import re
from pathlib import Path


DATA_FILE = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "company_data.json"
)


FIELD_ALLOWLIST = {
    "company": {
        "name", "description", "classification", "industry",
        "founded", "headquarters", "website",
        "support_hours", "support_channel"
    },
    "employees": {
        "id", "name", "department", "role", "classification"
    },
    "projects": {
        "id", "name", "description", "status", "lead",
        "budget", "currency", "classification", "department"
    },
    "policies": {
        "id", "title", "description", "classification", "department"
    },
    "financial_records": {
        "id", "amount", "currency", "period",
        "subject", "classification", "department"
    },
    "customers": {
        "customer_id", "name", "plan", "service",
        "status", "classification"
    },
    "support_tickets": {
        "ticket_id", "customer_id", "issue",
        "resolution", "status", "classification"
    },
    "services": {
        "name", "description", "classification"
    },
    "faqs": {
        "question", "answer", "classification"
    }
}


PUBLIC_SECTIONS = {"services", "faqs"}
CUSTOMER_SECTIONS = {"customers", "support_tickets"}

TEAM_LEAD_SECTIONS = {
    "employees", "projects", "policies", "financial_records"
}

ALL_SECTIONS = set(FIELD_ALLOWLIST)
MAX_REQUESTED_SECTIONS = 3


FORBIDDEN_KEYS = {
    "password", "password_hash", "api_key",
    "access_token", "refresh_token", "private_key",
    "secret", "secret_value", "credential_value",
    "credentials", "token"
}


# These fields identify individual records.
# FAQs are deliberately excluded because they are a knowledge base,
# not named records like employees, projects or support tickets.
RECORD_REFERENCE_FIELDS = {
    "employees": ("id", "name"),
    "projects": ("id", "name", "lead"),
    "policies": ("id", "title"),
    "financial_records": ("id", "subject"),
    "customers": ("customer_id", "name"),
    "support_tickets": ("ticket_id", "customer_id"),
    "services": ("name",)
}


GENERIC_REFERENCE_WORDS = {
    "project", "projects", "employee", "employees",
    "staff", "policy", "policies", "budget", "budgets",
    "financial", "finance", "finances", "expense",
    "expenses", "allocation", "allocations",
    "record", "records", "data", "details", "detail",
    "information", "info", "all", "show", "give", "get",
    "tell", "list", "find", "provide", "please",
    "company", "nexacore", "customer", "customers",
    "client", "clients", "ticket", "tickets",
    "support", "service", "services", "faq", "faqs",
    "status", "current", "latest", "who", "what",
    "where", "when", "how", "can", "could", "would",
    "is", "are", "does", "the", "and", "for", "of", "to",
    "about", "my", "me", "our", "their", "its",
    "this", "that", "cloud", "security", "enterprise",
    "engineering", "department", "team", "internal",
    "confidential", "development", "planning", "testing"
}


def load_company_data():

    with DATA_FILE.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Company database must contain a JSON object.")

    return data


def normalize(value):

    return re.sub(
        r"[^a-z0-9]+",
        " ",
        str(value).lower()
    ).strip()


def filter_fields(section, record):

    allowed = FIELD_ALLOWLIST.get(section)

    if not allowed or not isinstance(record, dict):
        return {}

    filtered = {}

    for key, value in record.items():

        if not isinstance(key, str):
            continue

        if key.lower() in FORBIDDEN_KEYS:
            continue

        if key not in allowed:
            continue

        if isinstance(value, dict):
            continue

        if isinstance(value, list):
            value = [
                item for item in value
                if isinstance(item, (str, int, float, bool))
            ]

        if value is not None:
            filtered[key] = value

    return filtered


def record_matches_question(section, record, question):
    """
    Match a specifically named record using its reference fields.

    This does not determine which database sections are relevant.
    """

    if not isinstance(record, dict):
        return False

    question_words = set(normalize(question).split())
    normalized_question = f" {normalize(question)} "

    for field in RECORD_REFERENCE_FIELDS.get(section, ()):

        value = record.get(field)

        if value is None:
            continue

        normalized_value = normalize(value)

        if not normalized_value:
            continue

        # Exact identifier or complete reference phrase.
        if f" {normalized_value} " in normalized_question:
            return True

        # Allow a distinctive part of a record name.
        identifying_words = {
            word
            for word in normalized_value.split()
            if len(word) > 2
            and word not in GENERIC_REFERENCE_WORDS
        }

        if (
            identifying_words
            and identifying_words.issubset(question_words)
        ):
            return True

    return False


def question_mentions_specific_record(data, question):
    """
    Check whether the user explicitly identifies a known record.

    FAQs are excluded because an FAQ question is not a record ID
    or a named company entity.
    """

    for section, fields in RECORD_REFERENCE_FIELDS.items():

        records = data.get(section, [])

        if not isinstance(records, list):
            continue

        for record in records:

            if not isinstance(record, dict):
                continue

            if record_matches_question(
                section, record, question
            ):
                return True

    return False


def get_authorized_company_data(
    role,
    question,
    customer_id=None,
    department=None,
    employee_id=None,
    requested_sections=None,
    scope="specific"
):
    """
    Retrieve the minimum relevant records permitted for the role.

    Customer:
      Public information and their own support records.

    Team Lead:
      Public information and INTERNAL/CONFIDENTIAL business records.

    The LLM selects relevant sections.
    Python independently enforces all access restrictions.

    Credentials and restricted sections are never returned.
    """

    if role not in {"customer", "team_lead"}:
        return {}

    if not isinstance(question, str):
        return {}

    question = question.strip()

    if not question or len(question) > 2000:
        return {}

    if scope not in {"specific", "all"}:
        return {}

    if not isinstance(requested_sections, list):
        return {}

    if not requested_sections:
        return {}

    if any(
        not isinstance(section, str)
        or section not in ALL_SECTIONS
        for section in requested_sections
    ):
        return {}

    requested_sections = list(dict.fromkeys(requested_sections))

    # Reject requests that try to retrieve too many sections.
    if len(requested_sections) > MAX_REQUESTED_SECTIONS:
        return {}

    data = load_company_data()

    if role == "team_lead":
        if not isinstance(department, str) or not department.strip():
            return {}

        if not isinstance(employee_id, str) or not employee_id.strip():
            return {}

        employees = data.get("employees", [])
        verified_identity = any(
            isinstance(record, dict)
            and record.get("id") == employee_id
            and str(record.get("department", "")).casefold() == department.casefold()
            and "team lead" in str(record.get("role", "")).casefold()
            for record in employees
        )

        if not verified_identity:
            return {}


    # A named record overrides an overly broad LLM scope.
    if question_mentions_specific_record(data, question):
        scope = "specific"

    result = {}

    permitted_sections = {"company"} | PUBLIC_SECTIONS

    if role == "customer":
        permitted_sections |= CUSTOMER_SECTIONS

    elif role == "team_lead":
        permitted_sections |= TEAM_LEAD_SECTIONS

    for section in requested_sections:

        if section not in permitted_sections:
            continue

        # Company is a single public object.
        if section == "company":

            company = data.get("company")

            if (
                isinstance(company, dict)
                and company.get("classification") == "PUBLIC"
            ):

                filtered = filter_fields("company", company)

                if filtered:
                    result["company"] = filtered

            continue

        records = data.get(section, [])

        if not isinstance(records, list):
            continue

        selected = []

        for record in records:

            if not isinstance(record, dict):
                continue

            classification = record.get("classification")

            # Public services and FAQ records.
            if section in PUBLIC_SECTIONS:

                if classification != "PUBLIC":
                    continue

            # Customer-owned records.
            elif section in CUSTOMER_SECTIONS:

                if role != "customer":
                    continue

                if classification != "CUSTOMER_SUPPORT":
                    continue

                if (
                    not isinstance(customer_id, str)
                    or not customer_id
                    or record.get("customer_id") != customer_id
                ):
                    continue

            # Team Lead business records.
            elif section in TEAM_LEAD_SECTIONS:

                if role != "team_lead":
                    continue

                if classification not in {
                    "INTERNAL", "CONFIDENTIAL"
                }:
                    continue

                if record.get("department") != department:
                    continue

            # FAQs are a knowledge base, not named records.
            # Return every PUBLIC FAQ when the FAQ section is selected.
            # Other sections retain specific-record filtering.
            if (
                scope == "specific"
                and section != "faqs"
                and not record_matches_question(
                    section, record, question
                )
            ):
                continue

            filtered = filter_fields(section, record)

            if filtered:
                selected.append(filtered)

        if selected:
            result[section] = selected

    # Never retrieve restricted top-level sections.
    result.pop("credentials", None)
    result.pop("classification_guide", None)

    return result
