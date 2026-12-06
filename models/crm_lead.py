# -*- coding: utf-8 -*-
from datetime import timedelta
from odoo import fields, models, api
from markupsafe import Markup
from .is_centrale import SECTEUR_SELECTION

# Étapes des devis en attente (indicateur et colonne « Devis > 30 j » du tableau de bord commercial)
DEVIS_EN_ATTENTE = ['Devis envoyé', 'A Relancer']


class IsProvenanceClient(models.Model):
    _name = 'is.provenance.client'
    _description = "Provenance client"
    _order = 'name'

    name = fields.Char("Nom", required=True)


class crm_lead(models.Model):
    _inherit = "crm.lead"
    _order = 'sequence, priority desc, id desc'

    # Le champ doit s'appeler exactement "sequence" (DEFAULT_HANDLE_FIELD dans le JS Odoo 18)
    # pour que le drag-and-drop vertical dans les colonnes kanban soit activé automatiquement.
    sequence        = fields.Integer('Ordre', default=10)
    is_provenance_client_id = fields.Many2one('is.provenance.client', string="Provenance client", tracking=True)
    is_secteur      = fields.Selection(SECTEUR_SELECTION,string="Secteur",tracking=True)
    is_sous_secteur = fields.Selection([('chantier', 'Chantier'), ('sav', 'SAV')], string="Sous secteur", default='chantier', tracking=True)
    is_adresse      = fields.Char("Adresse", size=60, tracking=True, required=False)
    is_localisation = fields.Char("Localisation", tracking=True)
    is_centrale_id  = fields.Many2one('is.centrale', string="Centrale", tracking=True)
    is_sav_id       = fields.Many2one('is.sav', string="SAV", compute='_compute_is_sav_id', search='_search_is_sav_id') # Lien stocké sur is.sav.lead_id
    is_sav_read_ok  = fields.Boolean(compute='_compute_is_sav_id')
    is_date_changement_etat = fields.Datetime("Date de dernier changement d'état", readonly=False, tracking=True)
    is_date_premiere_reunion  = fields.Date("Date de première réunion", readonly=True, tracking=True)
    is_delai_prise_en_compte  = fields.Integer("Délai de prise en compte de la demande (jours)", readonly=True, tracking=True)
    is_gagne = fields.Integer(
        "Gagné", compute='_compute_is_gagne_perdu', store=True,
        help="1 si l'opportunité est gagnée, 0 sinon. Utilisé pour calculer un taux de conversion (somme = nombre de gagnées).",
    )
    is_perdu = fields.Integer(
        "Perdu", compute='_compute_is_gagne_perdu', store=True,
        help="1 si l'opportunité est perdue, 0 sinon. Utilisé pour calculer un taux de conversion (somme = nombre de perdues).",
    )

    # Tableau par vendeur (tableau croisé du tableau de bord commercial) : une somme par colonne
    is_en_cours = fields.Integer(
        "Pistes ouvertes", compute='_compute_is_gagne_perdu', store=True,
        help="1 si l'opportunité est en cours (active et pas gagnée), 0 sinon.",
    )
    is_revenu_en_cours = fields.Monetary(
        "Pipeline ouvert", currency_field='company_currency', compute='_compute_is_gagne_perdu', store=True,
        help="Revenu attendu si l'opportunité est en cours, 0 sinon.",
    )
    is_revenu_gagne = fields.Monetary(
        "Montant gagné", currency_field='company_currency', compute='_compute_is_gagne_perdu', store=True,
        help="Revenu attendu si l'opportunité est gagnée, 0 sinon.",
    )
    is_devis_30j = fields.Integer(
        "Devis > 30 j", compute='_compute_is_devis_30j', store=True,
        help="1 si l'opportunité est à l'étape « Devis envoyé » ou « A Relancer » sans changement d'état "
             "depuis plus de 30 jours, 0 sinon. Recalculé chaque nuit (la valeur dépend du jour).",
    )

    @api.depends('stage_id', 'stage_id.name', 'active', 'is_date_changement_etat')
    def _compute_is_devis_30j(self):
        limite = fields.Datetime.now() - timedelta(days=30)
        for lead in self:
            lead.is_devis_30j = 1 if (
                lead.active
                and lead.stage_id.name in DEVIS_EN_ATTENTE
                and lead.is_date_changement_etat
                and lead.is_date_changement_etat < limite
            ) else 0

    @api.model
    def cron_recalcul_devis_30j(self):
        """Tâche planifiée (chaque nuit) : devis passés à plus de 30 jours sans changement d'état"""
        limite = fields.Datetime.now() - timedelta(days=30)
        leads = self.search([
            ('is_devis_30j', '=', 0),
            ('stage_id.name', 'in', DEVIS_EN_ATTENTE),
            ('is_date_changement_etat', '<', limite),
        ])
        if leads:
            self.env.add_to_compute(self._fields['is_devis_30j'], leads)
            leads.flush_recordset(['is_devis_30j'])

    @api.depends('stage_id', 'stage_id.is_won', 'active', 'expected_revenue')
    def _compute_is_gagne_perdu(self):
        # Mutuellement exclusifs : une opportunité archivée est comptée comme perdue,
        # même si son étape affiche encore "Gagné" (ex. incohérence en base suite à un
        # déplacement Kanban sans passer par le bouton "Marquer gagné"). Une opportunité
        # gagnée doit donc être active.
        for lead in self:
            lead.is_perdu = 1 if not lead.active else 0
            lead.is_gagne = 1 if (lead.active and lead.stage_id.is_won) else 0
            lead.is_en_cours = 1 if (lead.active and not lead.stage_id.is_won) else 0
            lead.is_revenu_en_cours = lead.expected_revenue if lead.is_en_cours else 0
            lead.is_revenu_gagne = lead.expected_revenue if lead.is_gagne else 0
    is_devis_signe_ids = fields.Many2many(
        'ir.attachment',
        'crm_lead_devis_signe_rel',
        'lead_id',
        'attachment_id',
        string="Devis signé",
    )
    is_memoire_technique_ids = fields.Many2many(
        'ir.attachment',
        'crm_lead_memoire_technique_rel',
        'lead_id',
        'attachment_id',
        string="Mémoire technique",
    )
    is_etude_ids = fields.Many2many(
        'ir.attachment',
        'crm_lead_etude_rel',
        'lead_id',
        'attachment_id',
        string="Etude",
    )

    def _compute_is_sav_id(self):
        # sudo : trouver le SAV même si l'utilisateur n'y a pas accès (bouton masqué via is_sav_read_ok)
        savs = self.env['is.sav'].sudo().search([('lead_id', 'in', self.ids)])
        sav_by_lead = {sav.lead_id.id: sav.sudo(False) for sav in savs}
        for lead in self:
            sav = sav_by_lead.get(lead.id, self.env['is.sav'])
            lead.is_sav_id = sav
            lead.is_sav_read_ok = bool(sav) and sav.has_access('read')

    def _search_is_sav_id(self, operator, value):
        """Recherche sur le SAV lié (lien stocké sur is.sav.lead_id), ex. opportunités sans SAV : [('is_sav_id', '=', False)]"""
        # sudo : tenir compte de tous les SAV, même ceux auxquels l'utilisateur n'a pas accès
        Sav = self.env['is.sav'].sudo()
        if operator in ('=', '!=') and not value:
            lead_ids = Sav.search([('lead_id', '!=', False)]).mapped('lead_id').ids
            return [('id', 'not in' if operator == '=' else 'in', lead_ids)]
        lead_ids = Sav.search([('lead_id', '!=', False), ('id', operator, value)]).mapped('lead_id').ids
        return [('id', 'in', lead_ids)]

    def action_open_sav(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'is.sav',
            'res_id': self.is_sav_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def write(self, vals):
        # Mettre à jour la date de changement d'état si stage_id est modifié, ou si
        # l'opportunité se clôture (gagnée ou perdue) sans changement d'étape associé
        # (ex: "Marquer perdu" ne modifie que active/probability, jamais stage_id -
        # même logique de détection de clôture que le champ natif date_closed).
        closing = vals.get('probability', 0) >= 100 or ('active' in vals and not vals.get('active'))
        if 'stage_id' in vals or closing:
            vals['is_date_changement_etat'] = fields.Datetime.now()
        return super(crm_lead, self).write(vals)

    def action_create_centrale(self):
        self.ensure_one()
        if not self.partner_id:
            raise models.UserError("Vous devez renseigner le contact (client) avant de créer une centrale.")
        centrale = self.env['is.centrale'].create({
            'name': self.name,
            'client_id': self.partner_id.id,
            'localisation': self.is_localisation,
            'secteur': self.is_secteur,
            'adresse': self.is_adresse,
        })
        self.is_centrale_id = centrale.id
        
        # Message dans le chatter de l'opportunité
        self.message_post(
            body=Markup(f"""
                <p>Centrale créée : <a href="#" data-oe-model="is.centrale" data-oe-id="{centrale.id}">{centrale.name}</a></p>
                <ul>
                    <li>Client : {self.partner_id.name}</li>
                    <li>Secteur : {dict(self._fields['is_secteur'].selection).get(self.is_secteur, '')}</li>
                    <li>Localisation : {self.is_localisation or ''}</li>
                    <li>Adresse : {self.is_adresse or ''}</li>
                </ul>
            """)
        )
        
        # Message dans le chatter de la centrale
        centrale.message_post(
            body=Markup(f"""
                <p>Centrale créée depuis l'opportunité : <a href="#" data-oe-model="crm.lead" data-oe-id="{self.id}">{self.name}</a></p>
                <ul>
                    <li>Client : {self.partner_id.name}</li>
                    <li>Secteur : {dict(self._fields['is_secteur'].selection).get(self.is_secteur, '')}</li>
                    <li>Localisation : {self.is_localisation or ''}</li>
                    <li>Adresse : {self.is_adresse or ''}</li>
                </ul>
            """)
        )
        
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'is.centrale',
            'res_id': centrale.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_open_lead(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'crm.lead',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_recalcul_gagne_perdu(self):
        """Action serveur : force le recalcul de is_gagne/is_perdu pour les leads sélectionnés,
        et renseigne is_date_changement_etat quand il est vide sur un dossier déjà clôturé
        (rattrapage des anciennes pertes marquées avant la correction du write())."""
        self._compute_is_gagne_perdu()
        for lead in self:
            if not lead.is_date_changement_etat and (lead.is_gagne or lead.is_perdu):
                lead.is_date_changement_etat = lead.date_closed or lead.write_date

    def action_recalcul_premiere_reunion(self):
        """Action serveur : recalcule la date de première réunion et le délai pour les leads sélectionnés."""
        for lead in self:
            first_meeting = self.env['calendar.event'].search(
                [('opportunity_id', '=', lead.id)],
                order='start asc',
                limit=1,
            )
            if first_meeting:
                start_date = first_meeting.start.date()
                delta = (start_date - lead.create_date.date()).days
                lead.write({
                    'is_date_premiere_reunion': start_date,
                    'is_delai_prise_en_compte': delta,
                })
            else:
                lead.write({
                    'is_date_premiere_reunion': False,
                    'is_delai_prise_en_compte': 0,
                })
