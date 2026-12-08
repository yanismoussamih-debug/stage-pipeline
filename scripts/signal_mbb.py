"""Note d'une offre (0–100) : ce que le stage apporte pour viser stratégie / M&A / conseil (MBB, banque d'affaires, fonds).
Utilisée par la vérification du matin pour noter les offres nouvelles avant de les ajouter au Sheet.
score2(entreprise, intitulé) -> (note, explication).

Grille (revue le 08/12/2026, au cas par cas sur 387 offres) :
  95 MBB · 88 M&A en banque d'affaires d'élite · 86 conseil en stratégie de rang 2 · 84 équipe d'investissement d'un fonds de premier plan
  82 M&A / coverage sectoriel en banque CIB · 80 M&A corporate d'un groupe phare, boutique de stratégie reconnue, deals d'un rang 2
  74 stratégie groupe d'un groupe phare, M&A corporate d'un grand groupe, boutique M&A mid-cap, financement d'acquisitions
  70 stratégie au siège d'un grand groupe, stratégie dans un Big Four, conseil interne d'un groupe phare, fonds mid-cap
  64 petit cabinet de stratégie, TS d'un Big Four, M&A d'une ETI · 60–56 stratégie appliquée à une fonction, conseil économique,
  conseil en management · 55 bras droit en start-up · 50–52 conseil de transformation thématique, crédit / financement
  < 50 data, risque, vente, marchés, back office, RH, ou hors de portée.
Un mot de l'intitulé ne suffit jamais à classer en M&A : « valuation », « Transaction Services » (paiements chez une banque),
« strategist » (marchés), « acquisition » (marketing) ont chacun leur règle.
"""
import re
import unicodedata


def n(s):
    s = unicodedata.normalize('NFKD', (s or ''))
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


def _set(*names):
    return {n(x) for x in names}


# ---------- entreprises ----------
MBB = _set("McKinsey & Company", "McKinsey", "Boston Consulting Group (BCG)", "BCG", "Bain & Company", "Bain")
T2 = _set("Roland Berger", "Oliver Wyman", "Kearney", "Arthur D. Little", "Arthur D. Little (ADL)", "L.E.K. Consulting",
          "OC&C Strategy Consultants", "Strategy& (PwC)", "Strategy&")
RESTRUCT = _set("AlixPartners", "Alvarez & Marsal")
BOUTIQUE = _set("Advancy", "CVA (Corporate Value Associates)", "Corporate Value Associates", "Corporate Value Associates (CVA)",
                "Eleven Strategy", "Estin & Co", "Emerton", "EMERTON GROUP", "Kéa", "Circle Strategy", "Altman Solon", "Indefi",
                "Advention Business Partners", "Altermind", "Ares & Co")
SMALLSTRAT = {n(k): v for k, v in {
    "Stanwell": 76, "Porsche Consulting": 70, "Eight Advisory (Stratégie & Opérations)": 68, "Eight Advisory": 68, "Singulier": 66,
    "Singulier by OMMAX": 66, "Alcimed": 62, "Bartle - Strategy & Innovation": 62, "Bartle": 62, "AFRY": 62,
    "AFRY Management Consulting": 62, "Operandi": 62, "CMI Strategies": 60, "CMI": 60, "Inverto | A BCG Company": 62}.items()}
MGMT = {n(k): v for k, v in {
    "Eurogroup Consulting": 58, "RYDGE Conseil": 60, "Julhiet Sterwen": 54, "Colombus Consulting": 54, "Management Solutions": 54,
    "Talisker": 54, "Sideby": 54, "ZEMPHI Partners": 54, "Hello Tomorrow": 54, "Egon Zehnder": 50, "SNCF Consulting": 52,
    "Artimon": 50, "Groupe SCET HTC": 50, "Groupe SCET": 50, "Scet": 50, "Mews Partners": 54, "Oresys": 52, "Algoé": 52,
    "iQo": 56, "Iqo": 56, "Tenzing Conseil": 56, "Dynergie": 54, "Starburst": 56, "Starburst Aerospace": 56, "YCE Partners": 54,
    "Yce Partners": 54, "Saegus": 54, "Frame": 56, "Axionable": 50, "Onepoint": 52, "FR004 ONEPOINT SAS": 52, "mc2i": 50,
    "Converteo": 48, "Citwell": 52, "Bloomco": 48, "Transformation Factory": 56, "TNP Consultants": 56, "Ailancy Advisory": 54,
    "Ailancy": 54, "Syndex": 52, "SECAFI": 56, "Opeo": 54, "Vertone": 56, "Nicomak": 46, "Strategia Partners": 58,
    "ScaleX Advisory": 56, "Argain Consulting Innovation": 50, "THiME": 50, "Quadrant RH": 40}.items()}
BIG4 = _set("Deloitte", "Deloitte (Monitor / Strategy)", "KPMG", "KPMG France", "KPMG (Advisory)", "PwC (Advisory)", "PwC Advisory",
            "PwC France", "PRICEWATERHOUSECOOPERS ADVISORY", "PRICEWATERHOUSECOOPERS AUDIT", "EY", "EY Consulting",
            "Accenture (Strategy & Consulting)", "Accenture", "Accenture France", "3500 Accenture S.A.S. Company", "Capgemini Invent")
AUDIT2 = _set("Forvis Mazars", "BDO France", "Baker Tilly France", "Grant Thornton France")
GENERALIST = _set("Wavestone", "BearingPoint", "Sia", "Sia Partners", "Capgemini", "Capgemini Engineering", "CGI", "Sopra Steria", "Talan",
                  "Artefact", "Extia", "ACXIAS", "Aon", "Avanade", "Publicis Sapient Strategy", "WPP Enterprise Solutions", "Keyrus")
ECON = _set("Compass Lexecon", "Charles River Associates", "Frontier Economics")
FIN_ADV = _set("FTI Consulting")
IB_ELITE = _set("Goldman Sachs", "Lazard", "Rothschild & Co", "Morgan Stanley", "J.P. Morgan", "JPMorgan", "JP Morgan", "Evercore",
                "Perella Weinberg Partners", "Centerview Partners", "PJT Partners", "Bank of America")
IB_MIDTOP = {n("Houlihan Lokey"): 86, n("Macquarie"): 84}
IB = _set("HSBC", "BNP Paribas", "BNP Paribas CIB", "Crédit Agricole CIB", "Natixis CIB", "Natixis", "Stifel Europe", "Stifel", "ING",
          "Kepler Cheuvreux", "Société Générale", "Société Générale CIB", "MUFG", "Citi", "Barclays", "Deutsche Bank", "UBS",
          "Bryan Garnier", "Oddo BHF", "Raymond James", "Jefferies", "Standard Chartered")
IB_BOUT = {n(k): v for k, v in {
    "AURIS Finance": 74, "Pax Corporate Finance": 74, "Blanche Capital": 74, "Clipperton": 74, "Cambon Partners": 74,
    "DC Advisory": 76, "Clairfield": 74, "Translink": 72, "Tevali Partners": 66, "ARC CAPITAL": 58}.items()}
PE_TOP = _set("Ardian", "Eurazeo", "Tikehau Capital", "TPG", "IK Partners", "Meridiam", "PAI Partners", "Wendel", "Astorg", "KKR",
              "CVC", "Bridgepoint", "Apax", "Antin Infrastructure Partners", "Five Arrows")
PE_MID = _set("RAISE", "Mutares France", "Mutares", "Andera Partners", "Siparex", "Naxicap", "Abenex", "Seven2", "Weinberg Capital")
SMALLFUND = {n(k): v for k, v in {
    "Marble": 64, "Hexa": 64, "daphni": 70, "Partech": 72, "Lita": 60, "Storen": 60, "Jpee": 60, "Yotta Capital Partners": 62,
    "The Boost Society (KLEY, HIFE, CAMPUS)": 52, "Kley": 52, "Iroko": 54, "Praemia Reim": 52, "Able": 54}.items()}
AM = _set("Amundi", "BNP Paribas Asset Management", "Fidelity International", "Ostrum Asset Management", "Principal Asset Management",
          "La Française", "Ofi Invest")
FLAGSHIP = _set(
    "Thales", "Air Liquide", "Dassault Systèmes", "Bouygues", "Bouygues Construction", "Bouygues Telecom", "Carrefour", "Renault",
    "Stellantis", "TotalEnergies", "Orange", "Pernod Ricard", "LVMH", "Louis Vuitton", "Christian Dior Couture", "Parfums Christian Dior",
    "Dior (Christian Dior Couture)", "Dior (Parfums Christian Dior)", "Guerlain", "Givenchy", "Sephora", "LVMH Client Services",
    "LVMH Perfumes & Cosmetics", "Schneider Electric", "Engie", "Safran", "Veolia", "L'Oréal", "Danone", "Hermès", "Chanel",
    "Balenciaga", "Saint Laurent", "Cartier", "Kering", "Airbus", "Edenred", "AXA", "AXA en France", "Crédit Agricole", "Groupe BPCE",
    "BPCE", "Michelin", "Sanofi", "Vinci", "VINCI Airports", "VINCI Concessions (VINCI Airports)", "Saint-Gobain", "Alstom", "Legrand",
    "Publicis", "Accor", "Amazon", "NVIDIA", "Salesforce", "Adobe", "Visa", "Mastercard", "Google", "Microsoft", "Apple", "Meta",
    "Pfizer", "Novartis", "AstraZeneca", "Johnson & Johnson", "Procter & Gamble", "Nestlé", "Mars", "Unilever", "Air France-KLM",
    "Coca-Cola Europacific Partners", "EssilorLuxottica", "BNP Paribas - CIB Consulting & Transformation", "BNP Paribas CIB Consulting")
LARGE = _set(
    "Rexel", "REXEL FRANCE", "Groupe Tf1", "TF1", "MBDA", "Ipsen", "Lacoste", "Franprix", "Monoprix", "Avril", "Forvia (Faurecia)",
    "OVHcloud", "Opella", "Savencia", "Volkswagen Group France", "BNP Paribas Real Estate", "Europ Assistance", "Eviden", "GTT",
    "Groupe ADP", "Worldline", "SYSTRA", "Bolloré", "Eiffage", "Abeille Assurances", "Euronext", "Coface", "La Banque Postale", "Macif",
    "FDJ UNITED", "CEVA Logistics", "Altarea", "SCOR", "Eramet", "Leboncoin", "Palantir", "Generali France", "Sony Music",
    "HelloFresh", "Hellofresh", "Fédération nationale du Crédit Agricole", "Crédit Mutuel Alliance Fédérale", "Bred Banque Populaire",
    "CNP Assurances", "Canal+", "Deezer", "Media Participations", "Webedia", "Havas", "Ipsos", "Siemens", "Valeo", "JLL",
    "Colliers France", "Atos", "Icade", "Klépierre", "Sodexo", "Elior", "Fnac Darty", "Decathlon", "Lagardère", "Arkema",
    "Air France", "SNCF", "RATP", "EDF", "Natran", "Doctolib", "La Poste Groupe", "La Poste", "Voodoo", "BlaBlaCar", "Qonto", "Alan", "Back Market", "Mirakl", "Pennylane",
    "Swile", "Ledger", "Contentsquare", "Lacoste", "Ralph Lauren", "The Estée Lauder Companies Inc.", "Philips", "BMW Group",
    "Europcar Mobility Group", "Fives", "Servier France", "Danone", "TikTok", "Hermès", "Amundi")
ETI = _set(
    "francebillet", "Vulcain Engineering Group", "Lynxeo", "PHOTOSOL", "RATP Dev", "LFB", "Butler Collection", "IRO PARIS", "ba&sh",
    "Roger Vivier", "Maison Alaïa", "Diptyque", "Rabanne", "Aramis Group", "EUROAPI", "Lefebvre Dalloz", "Vusion", "Pluxee", "Gameloft",
    "Africa Global Logistics", "Saft (filiale TotalEnergies)", "Safran.AI (ex Preligens)", "Neoen", "Celonis", "iad", "JESA",
    "Novetude Sante", "Greenyellow", "Technique Solaire", "Entegra", "RMS", "Atexo", "Dattak", "Ovrsea")
STARTUP = _set(
    "papernest", "Hello Watt", "Selectra", "Electra", "Dedale (ex-Software Club)", "gardefou", "Biologyst", "Incenteev", "Mendo",
    "Mendo 1", "Aggrega", "VoltaBack", "LittleBig Connection", "Edgar Suites", "Edgar Suites Service", "Castalie", "Climb", "Skello",
    "Paladin", "Respire", "KLIMA SCHOOL", "Klima School Andromede", "SAVANA", "Savana", "Riot", "Tryriot", "Walter Learning",
    "Tripica", "Dynamo Cycling", "L Etincelle 1", "L'Étincelle", "Parkours", "Arenametrix", "Campsider", "Batibig", "Selency", "Ecole M",
    "Koncrete", "Mercateam", "Morning", "Karmen", "Yavin", "Via Sana", "Ekie", "Zenior", "Revolty Fr", "Hosman", "Bbz Conseil",
    "Komu", "Work With Island", "CROWN Procurement", "leakmited", "Lokki", "DESKEO", "Finary", "Raison", "studycare", "Joko",
    "Vocca", "Starburst Aerospace", "Combo", "Naboo", "Hello Tomorrow")
PUBLIC = _set("AMF", "MEDEF", "Fondation de France", "Fondation De France Fr", "Société des grands projets", "Aphp", "AP-HP",
              "Ministere De La Culture", "Banque de France", "German Marshall Fund Of The US")
BANKISH = _set("La Banque Postale", "Crédit Agricole", "BPCE", "Groupe BPCE", "Bred Banque Populaire", "Crédit Mutuel Alliance Fédérale",
               "Coface", "Banque de France", "CNP Assurances", "Fédération nationale du Crédit Agricole")


def firm(d):
    k = n(d)
    if k == n("EY-Parthenon"): return "EYP"
    if k == n("Simon-Kucher"): return "SK"
    if k == n("Bpifrance"): return "BPI"
    for name, s in (("MBB", MBB), ("T2", T2), ("RESTRUCT", RESTRUCT), ("BOUTIQUE", BOUTIQUE), ("SMALLSTRAT", SMALLSTRAT), ("MGMT", MGMT),
                    ("BIG4", BIG4), ("AUDIT2", AUDIT2), ("GENERALIST", GENERALIST), ("ECON", ECON), ("FIN_ADV", FIN_ADV),
                    ("IB_ELITE", IB_ELITE), ("IB_MIDTOP", IB_MIDTOP), ("IB", IB), ("IB_BOUT", IB_BOUT), ("PE_TOP", PE_TOP),
                    ("PE_MID", PE_MID), ("SMALLFUND", SMALLFUND), ("AM", AM), ("FLAGSHIP", FLAGSHIP), ("LARGE", LARGE),
                    ("ETI", ETI), ("STARTUP", STARTUP), ("PUBLIC", PUBLIC)):
        if k in s: return name
    return "UNKNOWN"


# ---------- postes ----------
R = lambda p: re.compile(p, re.I)
MA = R(r"M&A|M & A|\bM et A\b|\bm a\b|\bfusions?\b|fusions?[- ]acquisitions?|acquisitions? (et|&) (investissements|cessions)|analyste acquisitions"
       r"|corporate develop|corp\.? ?dev|d[ée]veloppement corporate|due diligence|\bLBO\b|investment banking|deal advisory|deal origination"
       r"|transaction advisory|transaction strategy|merger|analyste participations|participations france|gestion de participations|\bdeals?\b|banquier conseil|capital solutions|\bFIG\b|\bECM\b")
TS = R(r"transaction services|\bTS\b")
CORPFIN = R(r"corporate finance|finance corporate|strategic finance|finance strat[ée]gique|strategic corporate finance")
LEVFIN = R(r"leveraged|acquisition finance|financement d'acquisition")
INVEST = R(r"private equity|capital[- ]investissement|growth equity|co-?invest|\bventure\b|\bVC\b|investment analyst|analyste investissement"
           r"|investissements?\b|\bfund\b|infrastructure|five arrows|\bFAPI\b")
STRAT = R(r"strat[ée]g(ie|ique|y)|strategy|strategic|startegy|stratgie|plan long terme|plan strat")
GROUP_STRAT = R(r"corporate strategy|strat[ée]gie corporate|strat[ée]gie groupe|group strategy|strategy analyst|analyste strat[ée]gi"
                r"|strat[ée]gie (et|&) (transformation|plan|d[ée]veloppement)|strategy (and|&) (transformation|m&a)|plan long terme"
                r"|plan strat[ée]gique|business strategy|strategy, governance|projets strat[ée]giques|strategic projects|strategic analysis"
                r"|stage strat[ée]gie\b|charg[ée].{0,3} de missions? strat[ée]gie|charg[ée].{0,3} d'[ée]tudes? strat[ée]giques?"
                r"|strategy intern|stage strat[ée]gie|chef de projet strat[ée]gie|consultant en strat[ée]gie|conseil en strat[ée]gie")
CHIEF = R(r"chief of staff|bras droit|founder'?s? associate|founders' associate|business associate|CEO office|bureau du CEO"
          r"|aupr[èe]s (de la direction|du secr[ée]taire g[ée]n[ée]ral|du directeur)|secr[ée]taire g[ée]n[ée]ral|pr[ée]sidence"
          r"|direction g[ée]n[ée]rale|assistant(e)? strat[ée]gique")
INTCONS = R(r"consultant(e)? interne|consulting interne|internal (strategic )?consult|conseil interne|consultant.? (en )?interne"
            r"|consulting & transformation|cib consulting|transformation office")
BA = R(r"business analys|analyste business|charg[ée].{0,3} de missions?|projets? transverses?|coordination strat")
ESG = R(r"\bRSE\b|\bCSR\b|\bESG\b|sustainab|durable|climat|biodiversit|environnement|[ée]co-?conception|d[ée]carbon|green|impact"
        r"|nature-based|transition [ée]nerg|energy transition|valorisation de la mati[èe]re|territoires? (&|et) transitions?")
# ce qui, dans une banque, n'est pas du M&A même si un mot y ressemble
BANK_MARKETS = R(r"data analyst|data scien|\brisk\b|risques?|valuation risk|\bsales\b|vente|strategist|strat[ée]giste|\brates\b|\btaux\b"
                 r"|trading|trader|markets?\b|march[ée]s|transaction services|cash management|payments?|paiements?|compliance"
                 r"|conformit|research|recherche|quant")
BANK_CREDIT = R(r"syndication|structur|real estate|immobili|cr[ée]dit|credit|lending|pr[êe]ts|financement de fonds|financements? (de projet|d'actifs)"
                r"|actifs r[ée]els")
BACKOFFICE = R(r"middle office|back office|support analyst|support [àa] |\bsupport\b|gestionnaire|op[ée]rations de march")
# rôles hors cible, quelle que soit l'entreprise
OFF_DATA = R(r"data analyst|data scien|data engineer|analytics(?! &)|customer analytics|growth .*data")
OFF_MKT = R(r"marketing|brand|d[ée]veloppement des marques|\bCRM\b|paid acquisition|acquisition (app|client|manager|media)|charg[ée].{0,3} d.?acquisition"
            r"|creative strategist|account strategist|social media|influence|communication(?! corporate)|relations presse|merchandis")
GROWTH = R(r"\bgrowth\b")
OFF_HR = R(r"\bRH\b|\bHR\b|\bDRH\b|ressources humaines|talent|recrutement|compensation|people strategy|\bformation\b")
OFF_TECH = R(r"\bCTO\b|d[ée]veloppe(ur|ment) (logiciel|syst[èe]me)|architecte|\bSI\b|\bIT\b|cyber|cloud|FPGA|linux|software|deployment strategist")
OFF_SALES = R(r"\bsales\b|business develop(er|pement)?(?! (et|&) strat)|commercial|key account|account manager|partenariats?|partnerships?")
FUNCTION = R(r"produit|product|client|customer|offre|r[ée]seau|network|insights?|[ée]tudes? (consommateurs|de march)|consumer|veille"
             r"|intelligence strat|innovation|communication|marketing|supply|achats|procurement|merch|immobili|real estate|partenariat"
             r"|partnership|business development|souscription|gestion de projet|project management|growth|merchants?|marchands?"
             r"|implantations?|traiteur|\bPGC\b|[ée]pargne|livraison|excellence op|analyse [ée]conomique|R&T|technolog|op[ée]rationnel"
             r"|march[ée] automobile|dispositifs m[ée]dicaux")
# stratégie de groupe sans ambiguïté
STRONG_GROUP = R(r"corporate strategy|strat[ée]gie corporate|strat[ée]gie groupe|group strategy|strategy analyst|analyste strat[ée]gique"
                 r"|plan long terme|business strategy|strat[ée]gie (et|&) transformation|strategy (and|&) transformation|ceo office"
                 r"|strategy, governance|conseil en strat[ée]gie|stratégie (et|&) d[ée]veloppement(?! [ée]pargne)")
SECTOR_ANALYSIS = R(r"analys\w* strat[ée]gique\w*\s*[-–]?\s*(automobile|industriel\w*)")
TRANSFO_PERF = R(r"transformation (&|et) performance|value creation")
PILOT = R(r"performance|pilotage|planification|planning|KPI|tableaux? de bord")
CONS_THEME = R(r"\bIT\b|\bSI\b|digital|num[ée]rique|\bdata\b|\bIA\b|\bAI\b|intelligence artificielle|cyber|cloud|SAP|ERP|ServiceNow|software"
               r"|technolog|change|achats|procurement|sourcing|supply|op[ée]ration|process|CRM|marketing|exp[ée]rience|customer|client|conformit"
               r"|compliance|risque|\brisk|contr[ôo]le interne|\bPMO\b|workforce|innovation|actuar|design|payments?|paiements?|fonction finance"
               r"|secteur public|public|sant[ée]|health|life sciences|banque|assurance|insurance|banking|financial services|retail|luxe"
               r"|energ|utilities|transport|mobilit|manufacturing|automotive|aviation|real estate|immobilier|agricul|biodiversit|territoires")
SUPPORT_IN_FIRM = R(r"learning|development \(poly|recruit|recrutement|events?\b|marketing|communication|graphi|office manager|knowledge"
                    r"|research analyst|research assistant|business developer")
TIER = {"FLAGSHIP": 0, "LARGE": 1, "ETI": 2, "UNKNOWN": 2, "PUBLIC": 2, "STARTUP": 3}
LAB = {"FLAGSHIP": "groupe phare", "LARGE": "grand groupe", "ETI": "ETI", "UNKNOWN": "entreprise de taille non vérifiée",
       "PUBLIC": "structure publique", "STARTUP": "start-up"}


def _esg(t, note, why, malus=8):
    m = ESG.search(t)
    if m and note >= 50:
        return note - malus, f"{why}, thème ESG ({m.group(0)}) (-{malus})"
    return note, why


def _consulting(f, d, t):
    k = n(d)
    sup = SUPPORT_IN_FIRM.search(t) and not re.search(r"consult", t, re.I)
    if f == "MBB":
        return (44, "Fonction support dans un cabinet MBB, pas du conseil") if sup else (95, "Conseil en stratégie, MBB")
    if re.search(r"\bMBA\b|USA|United States|Etats-Unis", t, re.I):
        return 40, "Stage réservé aux MBA ou basé aux États-Unis : hors de portée"
    if f == "T2":
        if sup: return 44, "Fonction support dans un cabinet de rang 2, pas du conseil"
        m = re.search(r"op[ée]rations|digital|\bIA\b|\bAI\b|technolog|data|risk|risque", t, re.I)
        if m: return 78, f"Rang 2, mais practice thématique ({m.group(0)}) : 86 -8"
        return 86, "Conseil en stratégie généraliste, cabinet de rang 2"
    if f == "EYP":
        if re.search(r"assurance|audit", t, re.I) and not STRAT.search(t): return 42, "Audit (assurance) chez EY, pas du conseil"
        if re.search(r"learning|deployment specialist|greece|poly", t, re.I): return 40, "Poste interne ou hors France chez EY"
        if MA.search(t) or TS.search(t) or re.search(r"restructuring|private equity|corporate finance|int[ée]gration|s[ée]paration", t, re.I):
            return 80, "Deals chez EY-Parthenon (M&A, restructuring, intégration) : transaction d'un rang 2"
        if STRAT.search(t): return 86, "Conseil en stratégie chez EY-Parthenon (rang 2)"
        return 48, "Conseil thématique chez EY, pas de la stratégie"
    if f == "SK":
        if re.search(r"healthcare|sant[ée]|life sciences", t, re.I): return 76, "Simon-Kucher (pricing / stratégie commerciale), practice santé (-4)"
        return 80, "Simon-Kucher (pricing / stratégie commerciale, quasi rang 2)"
    if f == "RESTRUCT":
        if re.search(r"dispute|investigation|forensic|litig", t, re.I): return 60, "Contentieux / enquêtes chez un cabinet de restructuring"
        if re.search(r"valuation|mod[ée]li", t, re.I): return 72, "Valorisation / modélisation : technique, proche des deals"
        return 80, "Conseil en restructuring / performance / transactions (A&M, AlixPartners)"
    if f == "BOUTIQUE":
        if sup: return 44, "Fonction support dans une boutique de stratégie"
        if re.search(r"candidature spontan", t, re.I): return 78, "Candidature spontanée en boutique de stratégie (pas d'offre ouverte, -2)"
        return _esg(t, 80, "Boutique de stratégie reconnue")
    if f == "SMALLSTRAT":
        return _esg(t, SMALLSTRAT[k], "Petit cabinet de stratégie")
    if f == "MGMT":
        b = MGMT[k]
        if re.search(r"restructuring|pr[ée]vention des difficult", t, re.I): b = max(b, 60)
        return _esg(t, b, "Conseil en management / transformation (petit cabinet)")
    if f == "ECON":
        return 58, "Conseil économique (concurrence, régulation) : analytique, pas de la stratégie"
    if f == "FIN_ADV":
        if CORPFIN.search(t) or MA.search(t): return 66, "Corporate finance chez FTI Consulting"
        return 56, "Conseil économique / régulation chez FTI Consulting"
    # Big Four, cabinets d'audit, cabinets généralistes
    big = f == "BIG4"; aud = f == "AUDIT2"
    if sup: return 42, "Fonction support dans un cabinet, pas du conseil"
    if re.search(r"monitor", t, re.I): return 74, "Monitor Deloitte (branche stratégie de Deloitte)"
    if re.search(r"secteur public|public|territori", t, re.I) and not MA.search(t):
        return 48, "Conseil secteur public : loin de la cible"
    if re.search(r"\bPMO\b|pilotage de programmes", t, re.I): return 48, "PMO / pilotage de programmes dans un cabinet : conseil opérationnel"
    if re.search(r"tech m&a|\bIT M&A|it due", t, re.I): return 58, "M&A tech (due diligence IT) dans un cabinet"
    if re.search(r"int[ée]gration (&|et) s[ée]paration|carve-out|due diligence commerciale", t, re.I):
        return _esg(t, 64, "Post-deal (intégration / séparation, carve-out) dans un cabinet")
    if re.search(r"[ée]valuation|mod[ée]lisation", t, re.I) and not STRAT.search(t): return 58, "Évaluation / modélisation financière dans un cabinet"
    if re.search(r"structured finance|finance structur", t, re.I): return 54, "Finance structurée dans un cabinet"
    if MA.search(t) or CORPFIN.search(t):
        b = 66 if (big or n(d) in _set("Forvis Mazars", "BDO France")) else 60
        if re.search(r"talan", n(d)): b = 58
        if re.search(r"extia", n(d)): b = 56
        return _esg(t, b, "M&A / corporate finance dans un " + ("Big Four / cabinet d'audit" if big or aud else "cabinet généraliste"))
    if TS.search(t) or re.search(r"deals?\b", t, re.I):
        if re.search(r"immobili|real estate", t, re.I): return 58, "Transaction services immobilier dans un cabinet"
        return _esg(t, 64 if (big or aud) else 58, "Transaction services (due diligence financière) dans un cabinet")
    if STRAT.search(t):
        if f == "GENERALIST" and re.search(r"sopra|talan|wavestone|artefact|capgemini$|cgi", n(d)):
            if re.search(r"paiement|payment|\bIA\b|\bAI\b|data", t, re.I): return 54, "Stratégie thématique (IT, paiements) dans un cabinet IT"
            return 58, "Stratégie dans un cabinet IT / data"
        if re.search(r"strat[ée]gie (&|et) op[ée]rations|strategy (&|and) operations|strategy (&|and) transformation|strat[ée]gie (&|et) transformation"
                     r"|strategy (&|and) performance", t, re.I):
            return (70 if big else 62), "Stratégie & transformation / opérations dans un " + ("Big Four" if big else "cabinet généraliste")
        th = CONS_THEME.search(t)
        if th:
            if big and re.search(r"management strategy|corporate", t, re.I): return 64, f"Stratégie / transformation sectorielle ({th.group(0)}) dans un Big Four"
            return (60 if (big or aud) else 56), f"Stratégie thématique ({th.group(0)}) dans un cabinet"
        return (72 if big else 64), "Stratégie dans un " + ("Big Four" if big else "cabinet généraliste")
    if CHIEF.search(t): return 60, "Chief of staff dans un cabinet de conseil"
    if re.search(r"fonction finance|pilotage de programmes|\bPMO\b|op[ée]rations financi", t, re.I):
        return (50 if not re.search(r"pilotage|PMO", t, re.I) else 48), "Transformation de la fonction finance / PMO : conseil opérationnel"
    m = ESG.search(t)
    if m: return 48, f"Conseil ESG / transition ({m.group(0)}) : hors cible"
    if re.search(r"\bIA\b|\bAI\b|artificial intelligence|intelligence artificielle|data|digital", t, re.I):
        return 50, "Conseil IA / data / digital : thématique tech"
    if re.search(r"innovation|nouvelles offres|conception", t, re.I): return 52, "Conseil innovation / offres dans un cabinet"
    if f == "GENERALIST" and re.search(r"wavestone", n(d)) or re.search(r"financial services|banque|banking|assurance|insurance|CIB|FSI", t, re.I):
        return 52, "Conseil services financiers (transformation)"
    if re.search(r"sant[ée]|health|[ée]nergie|energy|utilities", t, re.I) and big: return 50, "Conseil sectoriel (transformation) dans un Big Four"
    return 54, "Conseil en management / transformation dans un cabinet généraliste"


def _bank(f, d, t):
    base = {"IB_ELITE": 88, "IB": 82}.get(f) or IB_MIDTOP.get(n(d), 82)
    lab = {"IB_ELITE": "banque d'affaires d'élite", "IB": "banque CIB", "IB_MIDTOP": "banque d'affaires mid-cap de premier plan"}[f]
    if re.search(r"philanthrop", t, re.I): return 48, "Philanthropie dans une banque"
    if INVEST.search(t) and re.search(r"private equity|five arrows|FAPI|growth|investment analyst", t, re.I):
        if re.search(r"banque priv|private bank", t, re.I): return 58, "Private equity côté banque privée (sélection pour clients), pas un fonds direct"
        return 84, f"Investissement (private equity) dans une {lab}"
    if INTCONS.search(t): return 72, f"Conseil interne d'une {lab}"
    if re.search(r"(equity|debt) (and|&) (debt|equity) advisory|debt advisory|equity advisory|financing advisory|capital structure", t, re.I):
        return 76, f"Conseil en financement (equity & debt advisory) dans une {lab} : proche du M&A"
    if re.search(r"\bDCM\b|\bECM\b|debt capital markets|equity capital markets", t, re.I) and not re.search(r"M&A", t, re.I):
        return 56, f"Origination sur les marchés de capitaux (DCM / ECM) dans une {lab}, pas du M&A"
    if LEVFIN.search(t): return 74, "Financement d'acquisitions (LBO) en banque CIB : dette, pas du conseil M&A"
    if re.search(r"consultant sectoriel|[ée]tudes? sectorielles", t, re.I): return 62, "Études sectorielles pour le crédit : analytique, pas du M&A"
    if BACKOFFICE.search(t): return 48, f"Back / middle office ou support dans une {lab}, pas du M&A"
    if BANK_MARKETS.search(t) and not re.search(r"M&A|corporate finance|investment banking", t, re.I):
        m = BANK_MARKETS.search(t)
        return 45, f"Fonction de marché / data / vente ({m.group(0)}) dans une {lab}, pas du M&A"
    if BANK_CREDIT.search(t) and not re.search(r"M&A|corporate finance", t, re.I):
        return (50 if re.search(r"syndication|financement de fonds", t, re.I) else 52), f"Crédit / financement dans une {lab}, pas du M&A"
    if CORPFIN.search(t) and not re.search(r"M&A", t, re.I): return base - 2, f"Corporate finance (conseil) dans une {lab}"
    if re.search(r"sector|secteur|industry|healthcare|FIG|financial institutions", t, re.I) or MA.search(t) or \
            re.search(r"coverage|investment banking|banquier conseil|M&A advisory|corporate finance|capital solutions|ECM", t, re.I):
        if re.search(r"coverage", t, re.I) and f == "IB" and not re.search(r"sector|secteur|industry|healthcare|M&A|FIG", t, re.I):
            return 64, f"Coverage de grands groupes dans une {lab} : relation crédit plus que M&A"
        return base, f"M&A / coverage dans une {lab}"
    if f in ("IB_ELITE", "IB_MIDTOP") and re.search(r"analyst|analyste|lazardnext", t, re.I) and not STRAT.search(t):
        return base - 2, f"Analyste dans une {lab} (équipe de conseil, M&A probable)"
    if STRAT.search(t):
        if re.search(r"partnerships?|partenariats?|marketing|communication|client", t, re.I): return 56, f"Partenariats / fonction commerciale dans une {lab}"
        return 70, f"Stratégie interne d'une {lab}"
    return 48, f"Fonction support dans une {lab}, pas du M&A"


def _fund(f, d, t):
    k = n(d)
    if re.search(r"investor relations|relations investisseurs|capital markets|syndication|fund finance|fundraising|lev[ée]e de fonds|hub\b"
                 r"|product|communication|operations|marketing|philanthrop", t, re.I):
        return (66 if re.search(r"hub", t, re.I) else 50), "Fonction transverse dans un fonds (levée de fonds, produit, hub), pas l'équipe d'investissement"
    if f == "PE_TOP":
        if re.search(r"corporate development|strat[ée]g|M&A", t, re.I) and not re.search(r"private equity|investment analyst", t, re.I):
            return 80, "Stratégie / M&A / corporate development d'un groupe d'investissement de premier plan"
        return _esg(t, 84, "Investissement dans un fonds de premier plan", malus=4)
    if f == "PE_MID": return _esg(t, 72, "Investissement dans un fonds mid-cap", malus=4)
    b = SMALLFUND.get(k, 60)
    return _esg(t, b, "Investissement dans un petit fonds / VC" if b >= 60 else "Investissement dans une petite structure (immobilier, groupe)", malus=4)


def _company(f, d, t):
    tier = TIER[f]; lab = LAB[f]
    bankish = n(d) in BANKISH
    # 1. rôles hors cible (le mot « stratégie » dans l'intitulé n'y change rien)
    if BACKOFFICE.search(t) and (bankish or re.search(r"financement", t, re.I)):
        return (45 if re.search(r"gestionnaire|structur", t, re.I) else 48), f"Back / middle office ({lab}) : pas du M&A"
    if OFF_DATA.search(t) and not re.search(r"\bM&A\b", t, re.I):
        return (48 if STRAT.search(t) else 45), f"Poste de data / analytics ({lab}) : hors cible"
    if re.search(r"deployment strategist", t, re.I): return 52, "Deployment strategist : déploiement tech, pas de la stratégie"
    mk = OFF_MKT.search(t) or (GROWTH.search(t) and not STRAT.search(t))
    if mk and not CHIEF.search(t) and not re.search(r"corporate|M&A|acquisitions? (et|&)", t, re.I):
        if STRAT.search(t) and re.search(r"marketing strat[ée]gique|strat[ée]gie marketing|marketing strategy", t, re.I):
            return 46, f"Marketing stratégique ({lab}) : marketing"
        if STRAT.search(t) and re.search(r"communication", t, re.I):
            return 50, f"Pilotage stratégique et communication ({lab}) : surtout communication"
        return 44, f"Marketing / communication / growth ({lab}) : hors cible"
    if re.search(r"communication corporate", t, re.I) and STRAT.search(t):
        return 55, f"Stratégie et communication corporate ({lab}) : surtout communication"
    if OFF_HR.search(t) and not re.search(r"M&A", t, re.I):
        return (50 if (CHIEF.search(t) or INTCONS.search(t)) else 44), f"Poste RH ({lab}) : hors cible"
    if re.search(r"FPGA|linux|d[ée]veloppeur|developer|software engineer|architecte|PCI express", t, re.I) or \
            (OFF_TECH.search(t) and not STRAT.search(t) and not MA.search(t)):
        return (50 if CHIEF.search(t) else 42), f"Poste tech ({lab}) : hors cible"
    if CHIEF.search(t) and re.search(r"\bCTO\b", t, re.I): return 50, f"Bras droit du CTO ({lab}) : tech"
    if bankish or re.search(r"\bbanque|banking", n(d)):
        if re.search(r"coverage", t, re.I) and re.search(r"support", t, re.I): return 50, "Support à une équipe coverage : back office"
        if BANK_CREDIT.search(t) and not MA.search(t) and not STRAT.search(t):
            return (48 if re.search(r"analyse de cr|analyste de cr|credit analyst", t, re.I) else 50), f"Crédit / financement ({lab}) : pas du M&A"
        if re.search(r"coverage", t, re.I) and not MA.search(t): return 62, f"Coverage / relation client ({lab}) : pas du M&A"
    if BANK_CREDIT.search(t) and re.search(r"financement (de projet|d'actifs)|analyste de financement", t, re.I) and not STRAT.search(t):
        return (52 if MA.search(t) else 50), f"Financement de projet ({lab})"
    if re.search(r"souscription", t, re.I): return 50, f"Souscription / produit ({lab})"
    # 2. M&A / investissement en entreprise
    if re.search(r"ventures?\b", t, re.I) and tier == 0: return 74, f"Corporate venture ({lab})"
    if MA.search(t):
        if re.search(r"origination|prospection", t, re.I) and tier >= 2: return 54, f"Origination M&A (prospection) ({lab})"
        b = [80, 74, 64, 58][tier]
        if re.search(r"participations", t, re.I) and not re.search(r"M&A|fusion|acquisi", t, re.I): b = min(b, 72)
        if re.search(r"alternance", t, re.I): b -= 12
        return _esg(t, b, f"M&A / corporate development en entreprise ({lab})")
    if INVEST.search(t) and re.search(r"private equity|analyste investissement|investment|vc analyst", t, re.I):
        if re.search(r"march[ée]s financiers|asset management|gestion d'actifs|allocation|placements", t, re.I) and not re.search(r"private equity", t, re.I):
            return 48, f"Investissements sur les marchés financiers ({lab}) : gestion d'actifs, pas du private equity"
        if re.search(r"multigestion|s[ée]lection de fonds", t, re.I): return 56, "Sélection de fonds PE (multigestion)"
        if re.search(r"financement de fonds", t, re.I): return 50, "Financement de fonds PE (crédit bancaire)"
        b = [76, 70, 58, 54][tier]
        if re.search(r"immobili|real estate|asset management|scpi", t, re.I): b = min(b, 54)
        return _esg(t, b, f"Investissement / private equity ({lab})")
    if re.search(r"real estate transaction|transactions immobili", t, re.I): return 54, "Transactions immobilières"
    if re.search(r"valuation", t, re.I): return 56, f"Valorisation d'actifs ({lab}) : proche des deals, pas du M&A"
    if CORPFIN.search(t) or re.search(r"finance corporate|analyse finance", t, re.I):
        b = [58, 55, 52, 52][tier]
        if re.search(r"strategic finance", t, re.I) and tier == 0: b = 66
        return b, f"Corporate finance / finance stratégique au siège ({lab}) : plutôt FP&A"
    # 3. stratégie
    if INTCONS.search(t) or re.search(r"consulting interne|consultant interne", t, re.I):
        b = [70, 62, 56, 54][tier]
        if f == "PUBLIC": b = 52
        if re.search(r"organisation|efficacit|transformation h", t, re.I) and tier <= 1: b = min(b, 52 if f != "FLAGSHIP" else 66)
        if re.search(r"strat[ée]gi|strategy", t, re.I) and tier <= 1: b = max(b, 72 if tier == 0 else 66)
        return b, f"Conseil interne ({lab})"
    if CHIEF.search(t) and not GROUP_STRAT.search(t):
        if re.search(r"\bCFO\b|\bDAF\b|finance", t, re.I) and tier >= 2: return 52, f"Bras droit du CFO / DAF ({lab}) : finance opérationnelle"
        if re.search(r"business develop|commercial", t, re.I): return 50, f"Business developer / bras droit ({lab}) : commercial"
        if f == "PUBLIC": return (54 if re.search(r"pr[ée]sidence|cabinet", t, re.I) else 52), f"Chief of staff / présidence ({lab})"
        if re.search(r"communication", t, re.I): return 58, f"Assistant stratégie et communication auprès de la direction ({lab})"
        if re.search(r"ceo office|bureau du ceo", t, re.I): return [66, 66, 58, 55][tier], f"Bureau du CEO ({lab})"
        b = [66, 60, 56, 55][tier]
        return b, ("Bras droit / chief of staff dans une petite start-up" if tier == 3 else f"Bureau de la direction / chief of staff ({lab})")
    if STRAT.search(t) and re.search(r"salmon consulting|prospective", t, re.I):
        return 56, f"Conseil en stratégie et prospective dans une agence ({lab})"
    if STRAT.search(t) and ESG.search(t) and re.search(r"environnement|RSE|CSR|ESG|d[ée]carbon|[ée]co-?conception|biodiversit|climat|durable|sustainab", t, re.I):
        return 50, f"Stratégie environnementale / RSE ({lab}) : hors cible"
    if STRAT.search(t):
        th = FUNCTION.search(t)
        if re.search(r"veille|intelligence strat", t, re.I):
            return [60, 58, 54, 52][tier], f"Veille / intelligence stratégique ({lab})"
        if SECTOR_ANALYSIS.search(t):
            return [66, 58, 56, 54][tier], f"Analyse stratégique sectorielle ({lab})"
        if th and not re.search(r"corporate strategy|strat[ée]gie corporate|nouveau plan strat", t, re.I):
            b = [58, 56, 54, 52][tier]
            return _esg(t, b, f"Stratégie appliquée à une fonction ({th.group(0)}) ({lab})")
        if re.search(r"plan(ification)? strat[ée]gique|strategic planning|pilotage strat|performance", t, re.I) and \
                not re.search(r"nouveau plan|corporate strategy|strategy analyst|strat[ée]gie (et|&) transformation", t, re.I):
            return [66, 64, 58, 54][tier], f"Stratégie & performance / pilotage ({lab}) : beaucoup de pilotage"
        if re.search(r"projets? strat[ée]giques|strategic projects|strategic analysis|assistant", t, re.I) and not re.search(
                r"corporate strategy|strategy analyst|nouveau plan", t, re.I):
            b = [70, 64, 60, 56][tier]
            if re.search(r"client services|lacoste|monoprix", n(d) + " " + t, re.I): b = min(b, 64)
            return _esg(t, b, f"Projets stratégiques ({lab})")
        b = [74, 70, 62, 58][tier]
        if re.search(r"corporate strategy|strat[ée]gie corporate", t, re.I) and tier == 0: b = 78
        if re.search(r"ceo office|governance", t, re.I) and tier == 0: b = 76
        if re.search(r"nouveau plan strat", t, re.I): b -= 8
        if re.search(r"strat\w* (&|and|et) op[ée]rations", t, re.I): b -= 4
        m = re.search(r"\bIA\b|\bAI\b|digital|\bdata\b|\bIT\b", t)
        if m: b -= 8
        return _esg(t, b, f"Stratégie au siège ({lab})" + (f", thème {m.group(0)} (-8)" if m else ""))
    if TRANSFO_PERF.search(t):
        return [62, 58, 54, 52][tier], f"Programme de transformation / performance ({lab})"
    if CHIEF.search(t):
        if re.search(r"ceo office|bureau du ceo", t, re.I): return [66, 66, 58, 55][tier], f"Bureau du CEO ({lab})"
        return [66, 60, 56, 55][tier], f"Bureau de la direction ({lab})"
    if BA.search(t):
        if re.search(r"\bMOA\b|\bIT\b", t, re.I): return 48, f"Business analyst MOA / IT ({lab})"
        return [54, 52, 50, 50][tier], f"Business analyst / chargé de mission ({lab})"
    if re.search(r"consult", t, re.I): return [56, 52, 50, 48][tier], f"Conseil / projets en entreprise ({lab})"
    if OFF_SALES.search(t): return 48, f"Business development / commercial ({lab}) : hors cible"
    return [44, 42, 40, 40][tier], f"Fonction hors cible ({lab})"


def score2(d, e, r=None):
    """(note, explication) pour l'entreprise d et l'intitulé e. r est ignoré (gardé pour compatibilité)."""
    t = re.sub(r"strategic student program", "", e or '', flags=re.I)  # nom d'un programme de stages tech chez Siemens
    f = firm(d)
    if f in ("MBB", "T2", "EYP", "SK", "RESTRUCT", "BOUTIQUE", "SMALLSTRAT", "MGMT", "BIG4", "AUDIT2", "GENERALIST", "ECON", "FIN_ADV"):
        note, why = _consulting(f, d, t)
    elif f in ("IB_ELITE", "IB_MIDTOP", "IB"):
        note, why = _bank(f, d, t)
    elif n(d) in IB_BOUT:
        b = IB_BOUT[n(d)]
        if re.search(r"origination|prospection", t, re.I): note, why = 54, "Origination M&A (prospection de mandats) dans une petite structure"
        else: note, why = b, "M&A dans une boutique " + ("mid-cap reconnue" if b >= 72 else "de petite taille")
    elif f in ("PE_TOP", "PE_MID", "SMALLFUND"):
        note, why = _fund(f, d, t)
    elif f == "AM":
        if re.search(r"real estate transaction|transactions immobili", t, re.I): note, why = 54, "Transactions immobilières chez un gérant d'actifs"
        elif re.search(r"private equity|multigestion", t, re.I): note, why = 56, "Sélection de fonds PE (multigestion) chez un gérant d'actifs"
        elif re.search(r"pilotage strat|strat[ée]gie", t, re.I) and not re.search(r"investment strateg|strat[ée]giste|ESG|ETF", t, re.I):
            note, why = 54, "Pilotage stratégique chez un gérant d'actifs"
        else: note, why = 45, "Gestion d'actifs (recherche, gérant, ESG), pas de la stratégie"
    elif f == "BPI":
        if re.search(r"le lab|recherche|[ée]tudes", t, re.I): note, why = 52, "Études et recherche (Bpifrance Le Lab)"
        elif re.search(r"venture|\bVC\b|investissement|private equity|analyste.*(fonds|venture)", t, re.I):
            note, why = _esg(t, 74, "VC / investissement chez Bpifrance")
        elif re.search(r"PME", t, re.I): note, why = 64, "Conseil en stratégie aux PME (Bpifrance)"
        elif re.search(r"consultant interne|conseil interne", t, re.I): note, why = 72, "Conseil interne en stratégie chez Bpifrance"
        elif re.search(r"innovation|deeptech", t, re.I): note, why = 64, "Stratégie innovation chez Bpifrance : thématique"
        elif MA.search(t): note, why = 74, "M&A chez Bpifrance"
        else: note, why = _company("FLAGSHIP", d, t)
    else:
        note, why = _company(f, d, t)
    return note, f"{why} : {note}"


score = score2
