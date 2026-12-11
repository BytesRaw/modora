# SPDX-License-Identifier: Apache-2.0
"""A starting list of industries for companies (Contacts > Configuration > Industries)."""

from modora.data import record

INDUSTRIES = [
    ("agriculture", "Agriculture", "Farming, forestry and fishing"),
    ("mining", "Mining", "Mining, quarrying and extraction"),
    ("manufacturing", "Manufacturing", "Making and assembling goods"),
    ("energy", "Energy", "Electricity, gas, water and waste"),
    ("construction", "Construction", "Building and civil engineering"),
    ("retail", "Retail and wholesale", "Selling goods to businesses and consumers"),
    ("transport", "Transport and logistics", "Moving and storing goods and people"),
    ("hospitality", "Hospitality", "Hotels, restaurants and catering"),
    ("software", "Software and IT", "Software, hosting and IT services"),
    ("telecom", "Telecommunications", "Networks and communication services"),
    ("finance", "Finance and insurance", "Banking, insurance and investment"),
    ("real_estate", "Real estate", "Buying, selling and renting property"),
    ("services", "Professional services", "Consulting, legal, accounting and design"),
    ("public", "Public administration", "Government and public bodies"),
    ("education", "Education", "Schools, universities and training"),
    ("health", "Health and social care", "Hospitals, clinics and care"),
    ("media", "Media and entertainment", "Publishing, broadcasting, arts and sport"),
    ("nonprofit", "Non-profit", "Charities and associations"),
]

RECORDS = [
    record(f"industry_{key}", "contact.industry", name=name, full_name=full_name)
    for key, name, full_name in INDUSTRIES
]
