# Regulatory framing

This is design reasoning, not legal advice.

The project processes no personal data and no patient data, and is designed
to stay that way. The corpus is regulatory guidance and public trial registry
records with study-level information. The static demo has no forms, accounts,
cookies or analytics, so it collects nothing from visitors either.

| Rule | What matters here | How the design reflects it |
| --- | --- | --- |
| [GDPR, Regulation (EU) 2016/679](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=celex%3A32016R0679), Art. 9 | Health data is a special category, processing prohibited save for listed exceptions | Not ingested; a registry rule rejects sources flagged as containing personal data. Working with real data would require a legal basis, a DPIA (Art. 35), minimisation and pseudonymisation |
| [Spanish LOPDGDD, Organic Law 3/2018](https://www.boe.es/buscar/act.php?id=BOE-A-2018-16673), 17th additional provision | Governs health data processing in Spain, including research | Named as the framework for any extension with patient data; out of current scope |
| Medical Devices Regulation (EU) 2017/745 and [MDCG 2019-11 rev.1](https://health.ec.europa.eu/latest-updates/update-mdcg-2019-11-rev1-qualification-and-classification-software-regulation-eu-2017745-and-2025-06-17_en) (June 2025) | Software is a medical device depending on its intended purpose, e.g. supporting diagnosis or treatment decisions | Declared intended purpose: regulatory and methodological information for clinical development teams, not decisions about patients. Stated in the README and the site footer |
| [AI Act, Regulation (EU) 2024/1689](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=OJ%3AL_202401689) | Obligations by risk; high risk includes systems that are safety components of regulated products such as medical devices | Not in that case given its purpose; all model-generated text is labelled with the model that produced it |
| Instrument licences (NCI, EORTC, FACIT) | Item redistribution is prohibited | Metadata and link only, enforced since v0.0 |

Discretion is also a matter of tone: the site does not claim compliance or use
seals. It explains what data it does not touch, what it is for and where each
control lives, and lets the reader check.
