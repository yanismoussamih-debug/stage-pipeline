"""Note « Signal MBB » d'une offre (0–100) : ce que le stage apporte pour viser MBB puis les fonds souverains.
Utilisée par la vérification du matin pour noter les offres nouvelles avant de les ajouter au Sheet.
score2(entreprise, intitulé) -> (note, explication)."""
import re, json, unicodedata
def n(s):
    s = unicodedata.normalize('NFKD', (s or '')); s = ''.join(c for c in s if not unicodedata.combining(c))
    return s.lower()
# ---------- entreprises ----------
MBB = {"McKinsey & Company", "Boston Consulting Group (BCG)", "Bain & Company"}
T2 = {"Roland Berger", "Oliver Wyman", "Kearney", "Arthur D. Little", "L.E.K. Consulting", "OC&C Strategy Consultants", "Strategy& (PwC)", "EY-Parthenon", "Simon-Kucher"}
RESTRUCT = {"AlixPartners", "Alvarez & Marsal"}
BOUTIQUE = {"Advancy", "CVA (Corporate Value Associates)", "Corporate Value Associates", "Corporate Value Associates (CVA)", "Eleven Strategy", "Estin & Co", "Emerton", "EMERTON GROUP",
            "Kéa", "Circle Strategy", "Altman Solon", "Indefi", "Advention Business Partners", "Altermind", "Ares & Co", "Stanwell"}
SMALLSTRAT = {"CMI Strategies", "Alcimed", "Bartle - Strategy & Innovation", "Singulier", "Eight Advisory (Stratégie & Opérations)", "AFRY", "AFRY Management Consulting",
              "Inverto | A BCG Company", "Talisker", "Sideby", "Hello Tomorrow", "RYDGE Conseil", "Artimon", "ZEMPHI Partners", "Colombus Consulting", "Eurogroup Consulting",
              "Julhiet Sterwen", "Management Solutions", "Groupe SCET HTC", "SNCF Consulting", "Egon Zehnder"}
GENERALIST = {"Deloitte", "KPMG", "KPMG France", "KPMG (Advisory)", "PwC (Advisory)", "PwC France", "EY", "EY Consulting", "Accenture (Strategy & Consulting)", "3500 Accenture S.A.S. Company",
              "Forvis Mazars", "BDO France", "Baker Tilly France", "Grant Thornton France", "Capgemini Invent", "Capgemini", "Capgemini Engineering", "Wavestone", "BearingPoint", "Sia",
              "Sia Partners", "CGI", "Sopra Steria", "Talan", "Artefact", "Extia", "ACXIAS", "Aon"}
ECON = {"Compass Lexecon", "Charles River Associates", "Frontier Economics"}
IB_ELITE = {"Goldman Sachs", "Lazard", "Rothschild & Co", "Houlihan Lokey"}
IB = {"HSBC", "BNP Paribas", "Crédit Agricole CIB", "Natixis CIB", "Macquarie", "Stifel Europe", "ING", "Kepler Cheuvreux", "Natixis Wealth Management", "CACEIS (Crédit Agricole)"}
IB_BOUT = {"AURIS Finance", "Tevali Partners"}
FIN_ADV = {"FTI Consulting"}
PE_TOP = {"Ardian", "Eurazeo", "Tikehau Capital", "TPG", "IK Partners", "Meridiam"}
VC = {"daphni", "Partech"}
SMALLFUND = {"Lita", "ARC CAPITAL", "The Boost Society (KLEY, HIFE, CAMPUS)"}
AM = {"Amundi", "BNP Paribas Asset Management", "Fidelity International", "Ostrum Asset Management", "Principal Asset Management", "La Française"}
FLAGSHIP = {"Thales", "Air Liquide", "Dassault Systèmes", "Bouygues", "Bouygues Construction", "Bouygues Telecom", "Carrefour", "Renault", "Stellantis", "TotalEnergies", "Orange",
            "Pernod Ricard", "LVMH", "Louis Vuitton", "Christian Dior Couture", "Parfums Christian Dior", "Dior (Christian Dior Couture)", "Dior (Parfums Christian Dior)", "Guerlain",
            "Givenchy", "Givenchy (LVMH)", "Sephora", "SEPHORA", "LVMH Client Services", "LVMH Perfumes & Cosmetics", "Schneider Electric", "Engie", "ENGIE", "Safran", "Veolia",
            "L'Oréal", "Danone", "Hermès", "Chanel", "Balenciaga", "Saint Laurent", "Cartier", "Airbus", "Edenred", "AXA", "Crédit Agricole", "Groupe BPCE", "BPCE", "Michelin",
            "Amazon", "NVIDIA", "Salesforce", "Adobe", "Visa", "Pfizer", "Novartis", "AstraZeneca", "Johnson & Johnson", "Procter & Gamble", "Nestlé", "Mars", "Volkswagen Group France",
            "Air France-KLM", "Bpifrance"} - {"Volkswagen Group France"}
STARTUP = {"papernest", "Papernest", "Hello Watt", "Qonto", "Selectra", "Butler Collection", "Able", "Electra", "Dedale (ex-Software Club)", "gardefou", "Biologyst", "Incenteev",
           "Mendo", "Aggrega", "RMS", "VoltaBack", "LittleBig Connection", "Edgar Suites", "Castalie", "Climb", "Skello", "Paladin", "Respire", "KLIMA SCHOOL", "SAVANA"}
SCALEUP = {"Doctolib", "Qonto", "iad", "Skello", "LittleBig Connection"}
ETI = {"francebillet", "Keyrus", "Vulcain Engineering Group", "Lynxeo", "PHOTOSOL", "Natran", "RATP Dev", "LFB", "Butler Collection", "IRO PARIS", "ba&sh", "Roger Vivier", "Maison Alaïa",
       "Diptyque", "Rabanne", "Aramis Group", "EUROAPI", "Lefebvre Dalloz", "Vusion", "Pluxee", "Gameloft", "Africa Global Logistics", "Saft (filiale TotalEnergies)", "Safran.AI (ex Preligens)",
       "Neoen", "Celonis", "Hello Watt", "iad"}
PUBLIC = {"AMF", "MEDEF", "Fondation de France", "Société des grands projets"}
# le reste = grand groupe
def firm(d):
    for k, s in [("MBB", MBB), ("T2", T2), ("RESTRUCT", RESTRUCT), ("BOUTIQUE", BOUTIQUE), ("SMALLSTRAT", SMALLSTRAT), ("GENERALIST", GENERALIST), ("ECON", ECON),
                 ("IB_ELITE", IB_ELITE), ("IB", IB), ("IB_BOUT", IB_BOUT), ("FIN_ADV", FIN_ADV), ("PE_TOP", PE_TOP), ("VC", VC), ("SMALLFUND", SMALLFUND), ("AM", AM),
                 ("STARTUP", STARTUP), ("FLAGSHIP", FLAGSHIP), ("ETI", ETI), ("PUBLIC", PUBLIC)]:
        if d in s: return k
    return "LARGE"
# ---------- postes ----------
R = lambda p: re.compile(p, re.I)
MA = R(r"M&A|M & A|\bfusions?\b|acquisition|due diligence|transaction services|transaction strategy|\bTS\b|\bvaluation\b|corporate finance|financement structur|leveraged|\bLBO\b|\bECM\b|\bDCM\b|coverage|origination|restructuring|banquier conseil|investment banking|deal advisory|\bdeals?\b")
INVEST = R(r"private equity|capital[- ]investissement|growth equity|co-?invest|infrastructure|venture|\bVC\b|investment analyst|analyste investissement|\bfund\b|secondar|private debt|dette priv|participations")
STRAT = R(r"strat[ée]g|strategy|strategic|corporate develop|corp\.? dev|planification strat")
CHIEF = R(r"chief of staff|bras droit|founder'?s? associate|board associate|business associate|CEO office|bureau du CEO|aupr[èe]s de la direction|pr[ée]sidence|assistant strat[ée]gique|direction g[ée]n[ée]rale")
INTCONS = R(r"consultant interne|consulting interne|internal (strategic )?consult|conseil interne|consultant.? (en )?interne|transformation office|value creation")
BA = R(r"business analys|analyste business|business & strat|business performance|performance analyst|analyste performance|charg[ée].?e? de missions?|projets? strat[ée]g|projets? transverses?|coordination strat")
FUNC = R(r"contr[ôo]le de gestion|contr[ôo]leur|controlling|controller|FP&A|financial planning|pricing|revenue manag|revenue growth|marketing|brand|communication|\bRSE\b|\bCSR\b|\bESG\b|sustainab|durable|chef de projet|project manag|\bPMO\b|\bsales\b|vente|commercial|key account|business develop|partenariat|partnership|achats|procurement|sourcing|supply|logisti|op[ée]ration|\bRH\b|\bHR\b|talent|people|data analyst|data scien|product|produit|merch|tr[ée]sorerie|treasury|investor relations|relations investisseurs|g[ée]rant|portfolio manag|analyste actions|equity research|recherche|audit|conformit|compliance|juridique|insight|[ée]tudes? de march|veille|mécénat|philanthrop|reporting|capital markets|syndication|fundraising|lev[ée]e de fonds|capital management|wealth|patrimo|banque priv|gestion priv|client|\boffre|consommateur|consumer|go-to-market|\bGTM\b|grands comptes|network|\bprix\b|stocks?\b|demand planning|finops|fondation|harc[eè]lement|discrimin|diversit|inclusion|solutions consulting|avant-vente|presales|value engineering|r[ée]seau|immobili|planneur|planning strat")
THEME = R(r"\bIT\b|\bSI\b|digital|num[ée]rique|data|\bIA\b|\bAI\b|intelligence artificielle|cyber|cloud|SAP|ERP|tech\b|technolog|RSE|CSR|ESG|sustainab|durable|climat|[ée]nergie|RH|HR|people|talent|achats|procurement|sourcing|supply|op[ée]ration|marketing|client|CX|exp[ée]rience|innovation|risque|risk|conformit|compliance|finance|financ|actuar|assurance|banque|secteur public|public|immobilier|real estate|industrie|transport|mobilit|sant[ée]|health|life sciences|luxe|retail|consumer")
GENERAL_STRAT = R(r"strat[ée]gie (et|&) (transformation|op[ée]rations|d[ée]veloppement)|strategy (and|&) (transformation|operations)|business strategy|corporate strategy|strat[ée]gie groupe|group strategy|strategy analyst|analyste strat[ée]gique|conseil en strat[ée]gie|consultant en strat[ée]gie|strategy consult")
MGMTSMALL = {"Colombus Consulting", "Eurogroup Consulting", "Julhiet Sterwen", "Management Solutions", "Groupe SCET HTC", "Egon Zehnder", "Talisker", "Sideby", "Hello Tomorrow",
             "RYDGE Conseil", "Artimon", "ZEMPHI Partners", "SNCF Consulting"}
BIG4 = {"Deloitte", "KPMG", "KPMG France", "KPMG (Advisory)", "PwC (Advisory)", "PwC France", "EY", "EY Consulting", "Accenture (Strategy & Consulting)", "3500 Accenture S.A.S. Company", "Capgemini Invent"}
AUDIT2 = {"Forvis Mazars", "BDO France", "Baker Tilly France", "Grant Thornton France"}
CONS_THEME = R(r"\bIT\b|\bSI\b|digital|num[ée]rique|\bdata\b|\bIA\b|\bAI\b|intelligence artificielle|cyber|cloud|SAP|ERP|ServiceNow|software|platform|technolog|\bRSE\b|\bCSR\b|\bESG\b|sustainab|durable|sustainable|\bRH\b|\bHR\b|people|talent|change|achats|procurement|sourcing|supply|op[ée]ration|process|CRM|marketing|exp[ée]rience client|customer|conformit|compliance|risque|\brisk|contr[ôo]le interne|\bPMO\b|workforce|workplace|CTO|CIO|DSI|innovation|scientifique|actuar|design|relation client|expérience|frog")
SUPPORT_IN_FIRM = R(r"learning|development \(poly|recruit|recrutement|events?\b|marketing|communication|graphi|office manager|financial analyst|finance interne|knowledge|research analyst|research assistant")
CORPFIN = R(r"corporate finance|finance corporate|strategic finance|finance strat|financement|analyse financi")
DISPUTE = R(r"dispute|investigation|forensic|litig")
def lab_firm(f, d):
    return {"FLAGSHIP": "grand groupe phare", "LARGE": "grand groupe", "ETI": "ETI / marque moyenne", "STARTUP": "start-up", "PUBLIC": "structure publique / associative"}.get(f, d)
def score(d, e):
    t = e or ''; f = firm(d)
    if d in MGMTSMALL: f = "MGMTSMALL"
    ma, inv, strat, chief, ic, ba, func = (bool(x.search(t)) for x in (MA, INVEST, STRAT, CHIEF, INTCONS, BA, FUNC))
    gen = bool(GENERAL_STRAT.search(t)); cth = CONS_THEME.search(t); sup = bool(SUPPORT_IN_FIRM.search(t))
    # ---- cabinets de conseil en stratégie ----
    if f in ("MBB", "T2", "RESTRUCT", "BOUTIQUE", "SMALLSTRAT", "MGMTSMALL"):
        base = {"MBB": 95, "T2": 86, "RESTRUCT": 80, "BOUTIQUE": 78, "SMALLSTRAT": 66, "MGMTSMALL": 56}[f]
        fl = {"MBB": "MBB", "T2": "cabinet de stratégie de rang 2", "RESTRUCT": "conseil en restructuring / performance", "BOUTIQUE": "boutique de stratégie reconnue",
              "SMALLSTRAT": "petit cabinet de stratégie", "MGMTSMALL": "cabinet de conseil en management"}[f]
        if sup and not re.search(r"consult", t, re.I):
            return 44, f"Fonction support dans un {fl}, pas du conseil : 44"
        if DISPUTE.search(t): return base - 10, f"{fl[0].upper()+fl[1:]} : {base}, contentieux / enquêtes, pas de la stratégie (-10) = {base-10}"
        if cth and not gen:
            return base - 8, f"{fl[0].upper()+fl[1:]} : {base}, mission thématique ({cth.group(0)}) (-8) = {base-8}"
        return base, f"Stage de conseil, {fl} : {base}"
    if f in ("GENERALIST",):
        big = d in BIG4; aud = d in AUDIT2
        if re.search(r"monitor", t, re.I): return 84, "Monitor Deloitte (branche stratégie de Deloitte, rang 2) : 84"
        if sup and not re.search(r"consult", t, re.I): return 42, "Fonction support dans un cabinet, pas du conseil : 42"
        if ma and not re.search(r"\bIT M&A|tech m&a|it due|IT & ", t, re.I):
            b = 66 if (big or aud) else 60
            return b, f"Deals (M&A, transaction services) dans un {'Big Four / grand cabinet' if big or aud else 'cabinet généraliste'} : {b}"
        if (strat or gen) and not (cth and not gen):
            b = 70 if big else 64
            return b, f"Stratégie dans un {'Big Four / grand cabinet généraliste' if big else 'cabinet de conseil généraliste'} : {b}"
        b = 55 if (big or d in {"Wavestone", "BearingPoint", "Sia", "Sia Partners"} or aud) else 50
        if cth or ma: return b - 7, f"Conseil thématique ({(cth.group(0) if cth else 'IT M&A')}) dans un cabinet généraliste : {b} -7 = {b-7}"
        return b, f"Conseil en management / transformation : {b}"
    if f == "ECON":
        b = 62 - (2 if re.search(r"energy|[ée]nergie|r[ée]gulation", t, re.I) else 0)
        return b, f"Conseil économique (concurrence, régulation) : très analytique, pas de la stratégie : {b}"
    if f == "FIN_ADV":
        if ma or CORPFIN.search(t): return 66, "Corporate finance dans un cabinet de conseil financier : 66"
        return 60, "Conseil économique / régulation dans un cabinet de conseil financier : 60"
    # ---- banques ----
    if f in ("IB_ELITE", "IB", "IB_BOUT"):
        bl = {"IB_ELITE": ("banque d'affaires de premier plan", 84), "IB": ("banque CIB / internationale", 80), "IB_BOUT": ("boutique M&A", 72)}[f]
        if re.search(r"philanthrop", t, re.I): return 48, "Philanthropie dans une banque, pas de l'investissement : 48"
        if inv and re.search(r"private equity|growth|five arrows|investment analyst", t, re.I): return 82, f"Investissement (private equity) dans une {bl[0]} : 82"
        if ma or CORPFIN.search(t) or re.search(r"coverage|banquier", t, re.I): return bl[1], f"M&A / conseil financier dans une {bl[0]} : {bl[1]}"
        if strat and not func: return 68, f"Stratégie interne d'une {bl[0]} : 68"
        b = 45 + (3 if f == "IB_ELITE" else 0)
        return b, f"Fonction de marché / support dans une {bl[0]}, pas du M&A : {b}"
    # ---- fonds ----
    if f in ("PE_TOP", "VC", "SMALLFUND"):
        bl = {"PE_TOP": ("fonds reconnu (PE / infra)", 82), "VC": ("fonds de VC reconnu", 74), "SMALLFUND": ("petit fonds", 64)}[f]
        if re.search(r"investor relations|relations investisseurs|capital markets|syndication|fund finance|fundraising|lev[ée]e|partnership|product|\bESG\b|sustainab|communication|operations|marketing|philanthrop", t, re.I):
            return 50, f"Fonction transverse dans un {bl[0]} (levée de fonds, produit, ESG…), pas de l'investissement : 50"
        if re.search(r"corporate development|strat[ée]gie", t, re.I) and f == "PE_TOP":
            return 76, f"Stratégie / corporate development d'un {bl[0]} : 76"
        return bl[1], f"Investissement dans un {bl[0]} : {bl[1]}"
    if f == "AM":
        if re.search(r"real estate transaction|transactions immobili", t, re.I): return 58, "Transactions immobilières dans un gérant d'actifs : 58"
        if strat and not re.search(r"investment strateg|strat[ée]giste|ESG|ETF", t, re.I) and not func: return 66, "Stratégie au siège d'un gérant d'actifs : 66"
        return 45, "Gestion d'actifs (recherche, gérant, ESG), pas de la stratégie : 45"
    # ---- entreprises ----
    tier = {"FLAGSHIP": 0, "LARGE": 1, "ETI": 2, "STARTUP": 3, "PUBLIC": 2}[f]
    fl = lab_firm(f, d)
    if d == "Bpifrance" and (inv or ma): return 78, "Investissement / M&A chez Bpifrance (banque publique d'investissement) : 78"
    if ma or (inv and not func):
        if CORPFIN.search(t) and not re.search(r"M&A|fusion|acquisi|due diligence", t, re.I):
            b = [58, 55, 52, 50][tier]; return b, f"Corporate finance au siège ({fl}) : {b}"
        b = [74, 70, 64, 58][tier]; return b, f"M&A / corporate development en entreprise ({fl}) : {b}"
    if CORPFIN.search(t) and not func:
        b = [58, 55, 52, 50][tier]; return b, f"Finance d'entreprise au siège ({fl}) : {b}"
    if strat or gen:
        b = [72, 68, 62, 56][tier]
        th = FUNC.search(t) or (CONS_THEME.search(t) if not gen else None)
        if gen and re.search(r"op[ée]rations", t, re.I): return b - 2, f"Stratégie au siège ({fl}) : {b}, orientée opérations (-2) = {b-2}"
        if th and not gen:
            return b - 8, f"Stratégie appliquée à un métier ({th.group(0)}) ({fl}) : {b} -8 = {b-8}"
        return b, f"Stratégie au siège ({fl}) : {b}"
    if chief:
        if f == "STARTUP":
            b = 50 if d in SCALEUP else 46; return b, f"Bras droit / chief of staff en {'scale-up connue' if d in SCALEUP else 'start-up'} : {b}"
        b = [66, 62, 56, 46][tier]; return b, f"Bureau de la direction / chief of staff ({fl}) : {b}"
    if ic:
        b = [66, 62, 56, 50][tier]; return b, f"Conseil interne ({fl}) : {b}"
    if ba and not func:
        b = [56, 52, 48, 46][tier]; return b, f"Business analyst / chargé de mission ({fl}) : {b}"
    if re.search(r"consult", t, re.I) and not func:
        b = [56, 52, 48, 46][tier]; return b, f"Conseil / projets en entreprise ({fl}) : {b}"
    m = FUNC.search(t)
    b = [44, 42, 40, 40][tier]
    return b, f"Fonction support ({m.group(0) if m else 'poste opérationnel'}) ({fl}), signal MBB faible : {b}"
_score0 = score
OVR = {
 691: (62, "Évaluation d'actifs hôteliers (valuation) chez JLL, conseil immobilier : proche des deals, mais pas du M&A : 62"),
 637: (50, "Gestion des placements d'un assureur (investissements, marchés), pas du M&A : 50"),
 440: (70, "Private equity côté banque privée (sélection d'investissements pour les clients), pas un fonds de PE direct : 70"),
 657: (72, "Fonds d'infrastructure reconnu, mais équipe « HUB » à confirmer (investissement ou fonction transverse ?) : 72"),
 265: (45, "Recherche sur l'impact social (Y Analytics) dans un fonds, pas de l'investissement : 45"),
 225: (55, "Stage de rang 2 mais réservé aux MBA, aux États-Unis : hors de portée : 55"),
 459: (56, "Bpifrance Le Lab : études et recherche, pas de la stratégie d'entreprise : 56"),
 462: (44, "Notation ESG et performance extra-financière au siège : fonction support, signal MBB faible : 44"),
 670: (58, "Pilotage stratégique (planification, suivi de la performance) chez un gérant d'actifs : 58"),
 352: (48, "Stratégie d'investissement (allocation d'actifs) et data chez un assureur : finance de marché, pas de la stratégie d'entreprise : 48"),
 535: (58, "Origination M&A (prospection de mandats) dans une petite structure : 58"),
 629: (58, "Analyste investissement dans un petit groupe immobilier (résidences étudiantes) : 58"),
 250: (42, "Planning stratégique en agence (Artefact 3000), pas de la stratégie d'entreprise : 42"),
 698: (55, "Finance stratégique (proche FP&A / corporate finance) dans une ETI : 55"),
 357: (66, "Conseil interne de BNP Paribas (CIB Consulting & Transformation) : 66"),
 362: (60, "Conseil interne chez CACEIS (filiale de Crédit Agricole) : 60"),
 579: (60, "Chief of staff au bureau du CEO d'une division de Sopra Steria : 60"),
 190: (58, "Sélection de fonds de private equity (multigestion) chez un gérant d'actifs : 58"),
 366: (52, "Conseil business interne (avec l'IA) chez Dassault Systèmes : 52"),
 528: (66, "Conseil en stratégie auprès de PME (Bpifrance Accompagnement) : 66"),
}
def score2(d, e, r=None):
    t = e or ''
    if r is not None and int(r) in OVR: return OVR[int(r)]
    f = firm(d)
    # cabinets : EY-Parthenon = marque utilisée aussi pour des postes EY hors stratégie
    if d == "EY-Parthenon":
        if STRAT.search(t):
            cth = CONS_THEME.search(t)
            return (78, f"EY-Parthenon, stratégie : 86, mission thématique ({cth.group(0)}) (-8) = 78") if cth else (86, "Stage de conseil en stratégie chez EY-Parthenon (rang 2) : 86")
        if MA.search(t) or re.search(r"restructuring|private equity|deal", t, re.I):
            return 76, "Transactions chez EY-Parthenon (deals d'un cabinet de rang 2) : 76"
        if re.search(r"assurance|audit", t, re.I): return 42, "Audit (assurance) chez EY, pas du conseil : 42"
        return 48, "Conseil thématique chez EY (technologie, actuariat…), pas de la stratégie : 48"
    if d == "Simon-Kucher":
        cth = CONS_THEME.search(t)
        return (74, f"Simon-Kucher (stratégie commerciale et pricing) : 82, mission thématique ({cth.group(0)}) (-8) = 74") if cth else (82, "Stage de conseil chez Simon-Kucher (stratégie commerciale et pricing, quasi rang 2) : 82")
    if d == "Porsche Consulting": return 72, "Stage de conseil chez Porsche Consulting (conseil en opérations / stratégie) : 72"
    if f == "PE_TOP" and re.search(r"corporate development|strat[ée]g|\bM&A\b", t, re.I) and not re.search(r"private equity|infrastructure|investment analyst", t, re.I):
        return 76, "Stratégie / corporate development d'un fonds reconnu (pas l'équipe d'investissement) : 76"
    if f in ("IB_ELITE", "IB") and re.search(r"sector|secteur|industry", t, re.I) and not re.search(r"markets?|marchés", t, re.I):
        b = 84 if f == "IB_ELITE" else 80
        lb = "banque d'affaires de premier plan" if f == 'IB_ELITE' else 'banque CIB / internationale'
        return b, f"M&A / coverage sectoriel dans une {lb} : {b}"
    if f in ("IB_ELITE", "IB") and re.search(r"acquisition finance|leveraged|financement", t, re.I):
        return 76, "Financement d'acquisitions (dette) dans une banque CIB : 76"
    if f in ("FLAGSHIP", "LARGE", "ETI", "STARTUP", "PUBLIC"):
        tier = {"FLAGSHIP": 0, "LARGE": 1, "ETI": 2, "STARTUP": 3, "PUBLIC": 2}[f]; fl = lab_firm(f, d)
        if re.search(r"planneur|planning strat|brand strateg|media strateg", t, re.I):
            b = [44, 42, 40, 40][tier]; return b, f"Planning stratégique en agence (communication), pas de la stratégie d'entreprise : {b}"
        if re.search(r"\bDCM\b|debt capital|rating", t, re.I):
            b = [58, 55, 52, 50][tier]; return b, f"Financement / trésorerie au siège ({fl}) : {b}"
        if (STRAT.search(t) or GENERAL_STRAT.search(t)) and not MA.search(t) and not (INVEST.search(t) and not FUNC.search(t)):
            b = [72, 68, 62, 56][tier]
            m = FUNC.search(t)
            if m and re.match(r"op[ée]ration", m.group(0), re.I): return b - 2, f"Stratégie au siège ({fl}) : {b}, orientée opérations (-2) = {b-2}"
            if m: return b - 8, f"Stratégie appliquée à un métier ({m.group(0)}) ({fl}) : {b} -8 = {b-8}"
            if re.search(r"data analyst", t, re.I): return b - 6, f"Stratégie au siège ({fl}) : {b}, poste de data analyst (-6) = {b-6}"
            return b, f"Stratégie au siège ({fl}) : {b}"
    if f == "GENERALIST" and (STRAT.search(t) or GENERAL_STRAT.search(t)) and not re.search(r"monitor", t, re.I) and not SUPPORT_IN_FIRM.search(t):
        big = d in BIG4; b = 70 if big else 64
        if re.search(r"strat[ée]gie (et|&) op[ée]rations|strategy (and|&) operations", t, re.I): return b - 4, f"Stratégie & opérations dans un {'Big Four / grand cabinet' if big else 'cabinet généraliste'} : {b} -4 = {b-4}"
        cth = CONS_THEME.search(t)
        if cth: return b - 8, f"Stratégie thématique ({cth.group(0)}) dans un {'Big Four / grand cabinet' if big else 'cabinet généraliste'} : {b} -8 = {b-8}"
        return b, f"Stratégie dans un {'Big Four / grand cabinet généraliste' if big else 'cabinet de conseil généraliste'} : {b}"
    return _score0(d, e)
