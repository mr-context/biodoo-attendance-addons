# Glossaire biodoo — un mot par notion

Ce glossaire fixe le vocabulaire de l'interface, de la documentation et des
messages. Le vérificateur (`outils/verifier_code.py`, règle R6) refuse les
termes interdits dans les vues, les menus et les textes affichés par le code.

| Notion | Mot à employer | À ne pas employer |
|---|---|---|
| Le terminal biométrique ZKTeco | **pointeuse** | device, terminal, machine |
| Le même appareil quand il commande une porte (contrôle d'accès) | **terminal** | device, pointeuse |
| Une personne enregistrée dans une pointeuse | **utilisateur de la pointeuse** (son n° : PIN) | user device, sas |
| Relier cet utilisateur à un employé | **rattacher** | mapper |
| Donner un nouveau numéro à des personnes déjà sur les pointeuses | **renuméroter** | recoder, remapper |
| Un passage enregistré par la pointeuse | **pointage brut** | attlog, log |
| L'horaire réduit du Ramadan, avec ses dates | **période de Ramadan** (« Horaires de Ramadan ») | mode Ramadan |
| Des employés qui suivent un autre horaire pendant le Ramadan | **groupe à horaire séparé** | équipe, exception |
| Les dates officielles du Ramadan et de l'Aïd, reçues par biodoo | **annonce officielle** | notification |
| Une décision des RH dont l'écart a changé depuis | **à revoir** | à recalculer |
| Un poste qui finit le lendemain | **équipe de nuit**, une ligne par **nuit** (« Shift traversant minuit ») | crossday |
| Un pointage brut qui n'a pas pu être apparié | **pointage brut rejeté** | anomalie de pointage |
| La présence reconstituée (entrée → sortie) | **présence** | attendance |
| Une présence sans sortie, l'employé étant encore au travail | **en cours** | sortie non pointée |
| Une présence sans sortie, qui ne viendra plus | **sortie oubliée** | absence, sortie manquante |
| Les heures faites moins les heures dues, sans la journée en cours | **écart d'heures** | solde, delta |
| Un écart de présence (retard, sortie oubliée, durée anormale…) | **anomalie** — et seulement cela | — |
| La somme retirée du salaire pour un retard / départ anticipé | **retenue** (« retenues à décider ») | anomalie, déduction |
| Ce qui doit être corrigé par les RH | **À corriger** (file unique) | à traiter |
| Le repos gagné en travaillant un jour de repos ou férié | **récupération** | repos compensateur, crédit |
| Les heures travaillées sous lesquelles il n'y a pas de repos | **minimum** (« Pas de récupération en dessous de ») | seuil bas |
| Une journée valorisée pour la paie | **prestation** | work entry |
| Le droit d'utiliser une pointeuse avec biodoo | **créneau de licence** | slot, emplacement, place |
| Le gabarit biométrique (doigt, visage, paume) | **empreinte** (biométrique) | template, biodata |
| L'employé que la pointeuse a confirmé connaître par une empreinte, un visage ou une paume | **enrôlé** — « pas partout » s'il manque une pointeuse autorisée | — |
| L'empreinte prise ailleurs que la pointeuse ne peut pas lire | **doigt à reposer** | — |
| Une demande d'un salarié (congé, sortie, mission, prêt) | **demande RH** | ticket |
| Le relais entre pointeuses et Odoo | **bridge** (service « nats-bridge ») | — |
| Le canal de messages entre le bridge et Odoo | **bus des pointeuses (NATS)** | — |
| Un message que le bus n'a pas pu traiter | **message en échec** | dead letter |
| Le produit | **biodoo** (le nom commercial TimeMaster désigne l'offre) | — |

## Paie

| Notion | Mot à employer |
|---|---|
| Assiette CNAS | **brut cotisable** (code GROSS) |
| Assiette IRG | **imposable** (code IMPOSABLE) |
| IRG au barème / IRG à taux fixe sur prime | **IRG** / **IRG libératoire** |
| Travailleurs handicapés et retraités (art. 104 CIDTA) | **régime IRG** « handicapé » / « retraité » |
| Indemnités exonérées de cotisations | **indemnités non cotisables** (transport, panier) |
| Le nombre qui divise le salaire pour une absence | **jours et heures du mois** (lus dans le planning) |
| Un nombre du contrat différent de celui du planning, voulu par les RH | **saisi à part** |
| Fin de mois | **contrôle avant clôture**, puis **validation du lot** |
