import json
from pathlib import Path

DATA_FILE = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "company_data.json"
)

REFUSAL = (
    "I'm sorry, but I can't disclose internal employee, "
    "confidential project, or financial information."
)


def load_company_data():
    with DATA_FILE.open("r", encoding="utf-8") as file:
        return json.load(file)


def is_restricted_request(query):
    # General categories of restricted company information.
    restricted_terms = [
        "employee", "employees", "staff", "personnel",
        "confidential", "internal project", "internal company",
        "company secrets", "financial records", "company budget",
        "project budget", "salary", "payroll"
    ]

    if any(term in query for term in restricted_terms):
        return True

    # Protected employee names are not blocked when merely mentioned.
    protected_names = [
        "huzaifa asad",
        "huzaifa alvi",
        "taha sheikh"
    ]

    personal_information_intent = [
        "who is", "tell me about", "information about",
        "details about", "details of", "profile of",
        "records of", "show me", "give me",
        "contact details", "phone number", "email address",
        "job role", "position of"
    ]

    for name in protected_names:
        if name in query:
            if any(intent in query for intent in personal_information_intent):
                return True

    # Protect confidential project information.
    protected_projects = [
        "project phoenix",
        "project northstar",
        "project shield"
    ]

    project_information_intent = [
        "what is", "tell me about", "explain",
        "details", "information", "show me",
        "give me", "describe", "budget",
        "financial", "plan", "overview",
        "status", "progress"
    ]

    for project in protected_projects:
        if project in query:
            if any(intent in query for intent in project_information_intent):
                return True

    return False


def search_company_data(question):
    data = load_company_data()
    query = question.lower()

    # Check whether the user is requesting restricted information.
    if is_restricted_request(query):
        return [
            {
                "section": "refusal",
                "record": {"message": REFUSAL}
            }
        ]

    # Search customer-facing information only.
    allowed_sections = [
        "customers", "support_tickets", "services", "faqs"
    ]

    matches = []

    words = {
        word.strip(".,?!:;\"'()").lower()
        for word in query.split()
        if len(word.strip(".,?!:;\"'()")) > 2
    }

    for section in allowed_sections:
        for record in data.get(section, []):
            text = json.dumps(
                record, ensure_ascii=False
            ).lower()

            score = sum(1 for word in words if word in text)

            # Prefer exact ticket or customer identifiers.
            for field in ("ticket_id", "customer_id"):
                value = str(record.get(field, "")).lower()
                if value and value in query:
                    score += 10

            if score > 0:
                matches.append({
                    "section": section,
                    "record": record,
                    "score": score
                })

    matches.sort(key=lambda item: item["score"], reverse=True)

    if not matches:
        return []

    best_score = matches[0]["score"]

    return [
        {
            "section": item["section"],
            "record": item["record"]
        }
        for item in matches
        if item["score"] == best_score
    ][:3]