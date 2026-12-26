# stage-pipeline

Lit les sites carrières des employeurs de `config/entreprises.yaml` et `config/cabinets.yaml`
et sort un tableau des stages en Île-de-France (février–avril d'abord).

- Tourne chaque matin sur GitHub (onglet **Actions** > *Extraction des offres*), ou à la main avec **Run workflow**.
- Le tableau du jour est dans le run, rubrique **Artifacts** (`offres-N`, à télécharger).
- Règles : robots.txt respecté, une requête par seconde au plus par site, User-Agent honnête,
  rien sur LinkedIn ni Welcome to the Jungle, aucun contournement de captcha ou de connexion.
- Aucune donnée personnelle dans le dépôt : `data/`, `out/`, `logs/`, `inbox/` et le tracker restent sur le Mac.

## Notes

`scripts/note_fiche.py` note une offre d'après le texte de sa fiche : base de l'entreprise, puis missions réelles. Une fiche que le
robot n'a pas pu lire n'a pas de note : elle sort dans le journal en « À LIRE », et n'est jamais écartée pour une note basse.
Le journal donne aussi les stages écartés sur leur seul intitulé (« ÉCARTÉE »), et dit si le lien mène à l'employeur ou à une copie.
