"""Delivery-owned AI identification, independent of model and tenant copy."""
import re

AI_LABEL = 'AI assistant'
WEB_NOTICE = 'Replies may be AI-generated and can contain mistakes.'
MESSAGE_LABEL = 'AI assistant · AI-assisted reply'
EMAIL_NOTICE = 'AI-assisted reply. Please check important details with the business team.'


def valid_assistant_name(name):
    return (isinstance(name, str) and len(name) <= 80 and name.isprintable()
            and not any(mark in name for mark in ('://', '@', '·', '<', '>', 'www.')))


def message_reply(reply, name=None):
    label = MESSAGE_LABEL
    if valid_assistant_name(name) and name.strip() and name.strip() != 'Sales Assistant':
        custom = name.strip() + ' · AI-assisted reply'
        # The link formatter budgets for the standard label. Keep facts and links intact.
        if len(custom) + 2 + len(reply or '') <= 1600:
            label = custom
    prefix = label + '\n\n'
    return reply if not reply or reply.startswith(prefix) else prefix + reply


def team_message(text, business=''):
    """Label a WhatsApp reply written by a person, so it never looks like the assistant."""
    name = ' '.join(business.split())[:60] if isinstance(business, str) else ''
    label = (name + ' team' if valid_assistant_name(name) and name else 'The team') + ' · Reply from a person'
    return label + '\n\n' + text


def email_reply(reply):
    footer = '\n\n---\n' + EMAIL_NOTICE
    return reply if reply.endswith(footer) else reply + footer


_PHONE = {
    'en': {
        'automatic': 'V Seven AI assistant. We save text, not audio.',
        'review': 'V Seven AI assistant. We save text, not audio.',
        'question': 'How can I help? Press 0 to leave a message.',
        'message': 'Please say your message and how to reach you.',
        'retry': 'I did not hear you. Could you repeat that?',
        'still_there': 'Are you still there? Say something to keep talking, or I’ll end the call shortly.',
        'checking': 'Let me check.',
        'try_again': 'You can try again in a few words, or press zero for the team.',
        'last_turn': 'I have time for one last question.',
        'unclear': 'I missed that. Could you say it again?',
        'silent': 'No enquiry was received or saved. Please contact the business using its website. Goodbye.',
        'saved': 'Message saved for the team to review. Thank you.',
        'limit': 'The automated service has reached its limit. Please contact the business using its website.',
        'followup': "I can't answer that one right now. It's saved for the team to review.",
        'anything_else': 'Anything else?',
        'goodbye': 'Thank you for calling. Goodbye.',
        'unavailable': 'I cannot retrieve a reply for this call. Please contact the business using its website.',
        'website_pages': 'On the business website, you can visit {pages}.',
        'end': 'Please contact the team if you need further help.',
    },
    'fr': {
        'automatic': 'IA V Sept. Nous gardons le texte, pas l’audio.',
        'review': 'IA V Sept. Nous gardons le texte, pas l’audio.',
        'question': 'Comment pouvons-nous vous aider ? Appuyez sur 0 pour laisser un message à l’équipe.',
        'message': 'Veuillez expliquer votre demande et indiquer comment l’équipe peut vous contacter.',
        'retry': 'Je n’ai pas entendu votre demande. Veuillez parler ou appuyer sur 0 pour laisser un message à l’équipe.',
        'still_there': 'Vous êtes toujours là ? Parlez pour continuer, sinon je vais raccrocher.',
        'checking': 'Un instant, je vérifie.',
        'try_again': 'Vous pouvez réessayer en quelques mots ou appuyer sur 0 pour joindre l’équipe.',
        'last_turn': 'Je peux répondre à une dernière question.',
        'unclear': 'Je n’ai pas bien compris. Répétez votre demande lentement ou appuyez sur 0 pour laisser un message à l’équipe.',
        'silent': 'Aucune demande n’a été reçue ni enregistrée. Veuillez contacter l’entreprise sur son site. Au revoir.',
        'saved': 'Votre message a été enregistré pour examen par l’équipe. Aucune réservation ni modification de compte n’a été effectuée. Merci.',
        'limit': 'Le service automatisé a atteint sa limite. Veuillez contacter l’entreprise sur son site.',
        'followup': 'Votre demande a été enregistrée pour examen par l’équipe. Aucune réservation ni modification de compte n’a été effectuée.',
        'anything_else': 'Autre chose ?',
        'goodbye': 'Merci de votre appel. Au revoir.',
        'unavailable': 'Je ne trouve pas de réponse pour cet appel. Veuillez contacter l’entreprise sur son site.',
        'website_pages': 'Sur le site de l’entreprise, vous pouvez consulter {pages}.',
        'end': 'Veuillez contacter l’équipe pour toute aide supplémentaire.',
    },
    'es': {
        'automatic': 'IA de V Siete. Guardamos texto, no audio.',
        'review': 'IA de V Siete. Guardamos texto, no audio.',
        'question': '¿Cómo podemos ayudarle? Pulse 0 para dejar un mensaje al equipo.',
        'message': 'Explique su consulta e indique cómo quiere que el equipo se ponga en contacto con usted.',
        'retry': 'No he oído su consulta. Hable o pulse 0 para dejar un mensaje al equipo.',
        'still_there': '¿Sigue ahí? Hable para continuar o terminaré la llamada en unos segundos.',
        'checking': 'Un momento, lo estoy comprobando.',
        'try_again': 'Puede intentarlo de nuevo en pocas palabras o pulsar 0 para contactar con el equipo.',
        'last_turn': 'Tengo tiempo para una última pregunta.',
        'unclear': 'No he entendido bien. Repita su consulta despacio o pulse 0 para dejar un mensaje al equipo.',
        'silent': 'No se ha recibido ni guardado ninguna consulta. Contacte con la empresa a través de su web. Adiós.',
        'saved': 'Su mensaje se ha guardado para que el equipo lo revise. No se ha realizado ninguna reserva ni cambio de cuenta. Gracias.',
        'limit': 'El servicio automatizado ha alcanzado su límite. Contacte con la empresa a través de su web.',
        'followup': 'Su consulta se ha guardado para que el equipo la revise. No se ha realizado ninguna reserva ni cambio de cuenta.',
        'anything_else': '¿Algo más?',
        'goodbye': 'Gracias por su llamada. Adiós.',
        'unavailable': 'No puedo recuperar una respuesta para esta llamada. Contacte con la empresa a través de su web.',
        'website_pages': 'En la web de la empresa puede consultar {pages}.',
        'end': 'Contacte con el equipo si necesita más ayuda.',
    },
    'de': {
        'automatic': 'V Sieben KI. Wir speichern Text, keinen Ton.',
        'review': 'V Sieben KI. Wir speichern Text, keinen Ton.',
        'question': 'Wie können wir helfen? Drücken Sie 0, um dem Team eine Nachricht zu hinterlassen.',
        'message': 'Bitte nennen Sie Ihr Anliegen und wie das Team Sie kontaktieren soll.',
        'retry': 'Ich habe kein Anliegen gehört. Bitte sprechen Sie oder drücken Sie 0 für eine Nachricht an das Team.',
        'still_there': 'Sind Sie noch da? Bitte sagen Sie etwas, sonst beende ich gleich das Gespräch.',
        'checking': 'Einen Moment, ich prüfe das.',
        'try_again': 'Versuchen Sie es noch einmal in wenigen Worten oder drücken Sie 0 für das Team.',
        'last_turn': 'Ich habe noch Zeit für eine letzte Frage.',
        'unclear': 'Ich habe Sie nicht deutlich verstanden. Bitte wiederholen Sie Ihr Anliegen langsam oder drücken Sie 0 für eine Nachricht an das Team.',
        'silent': 'Es wurde kein Anliegen empfangen oder gespeichert. Bitte kontaktieren Sie das Unternehmen über seine Website. Auf Wiederhören.',
        'saved': 'Ihre Nachricht wurde zur Prüfung durch das Team gespeichert. Es wurde keine Buchung oder Kontoänderung vorgenommen. Vielen Dank.',
        'limit': 'Der automatisierte Dienst hat sein Limit erreicht. Bitte kontaktieren Sie das Unternehmen über seine Website.',
        'followup': 'Ihr Anliegen wurde zur Prüfung durch das Team gespeichert. Es wurde keine Buchung oder Kontoänderung vorgenommen.',
        'anything_else': 'Noch etwas?',
        'goodbye': 'Vielen Dank für Ihren Anruf. Auf Wiederhören.',
        'unavailable': 'Ich kann keine Antwort für diesen Anruf abrufen. Bitte kontaktieren Sie das Unternehmen über seine Website.',
        'website_pages': 'Auf der Website des Unternehmens finden Sie {pages}.',
        'end': 'Bitte kontaktieren Sie das Team, wenn Sie weitere Hilfe benötigen.',
    },
}


# Short English conversation lines. Kept here so their speech is saved and reused like the rest.
PHONE_COURTESY = {
    'hold': "Take your time. I'm here when you're ready.",
    'present': "I'm here. Go ahead.",
    'nothing_to_repeat': "I don't have an answer to repeat. What would you like to know?",
    'how_are_you': "I'm doing well, thanks for asking. What can I help you with?",
    'is_ai': "I'm an AI assistant, not a person. What would you like to know?",
    'welcome': "You're welcome. Is there anything else?",
    'okay': 'Is there anything else I can help with?',
    'no_problem': 'No problem. Is there anything else?',
    'go_ahead': 'Go ahead. What would you like to know?',
    'backup_line': 'No answer on the main line. Trying our backup number now.',
    'callback_offer': 'To request a callback, say call me back. Or ask another question.',
}


# Wording used only when the business has set a number to hand calls over to.
_HANDOVER = {
    'en': {
        'question': 'How can we help? Press 0 to speak to the team instead.',
        'message': 'Please say your enquiry and how you would like the team to contact you, or press 0 to speak to the team.',
        'retry': 'I did not hear you. Could you repeat that?',
        'unclear': 'I missed that. Could you say it again?',
        'anything_else': 'Anything else?',
        'connecting': 'Connecting you to the team now. If nobody can answer, you can leave a message.',
        'no_answer': 'Sorry, nobody on the team could take your call.',
    },
    'fr': {
        'question': 'Comment pouvons-nous vous aider ? Appuyez sur 0 pour parler à l’équipe.',
        'message': 'Veuillez expliquer votre demande et indiquer comment l’équipe peut vous contacter, ou appuyez sur 0 pour parler à l’équipe.',
        'retry': 'Je n’ai pas entendu votre demande. Veuillez parler ou appuyer sur 0 pour parler à l’équipe.',
        'unclear': 'Je n’ai pas bien compris. Répétez votre demande lentement ou appuyez sur 0 pour parler à l’équipe.',
        'anything_else': 'Autre chose ?',
        'connecting': 'Nous vous mettons en relation avec l’équipe. Si personne ne peut répondre, vous pourrez laisser un message.',
        'no_answer': 'Désolé, personne dans l’équipe n’a pu prendre votre appel.',
    },
    'es': {
        'question': '¿Cómo podemos ayudarle? Pulse 0 para hablar con el equipo.',
        'message': 'Explique su consulta e indique cómo quiere que el equipo se ponga en contacto con usted, o pulse 0 para hablar con el equipo.',
        'retry': 'No he oído su consulta. Hable o pulse 0 para hablar con el equipo.',
        'unclear': 'No he entendido bien. Repita su consulta despacio o pulse 0 para hablar con el equipo.',
        'anything_else': '¿Algo más?',
        'connecting': 'Le ponemos en contacto con el equipo. Si nadie puede atenderle, podrá dejar un mensaje.',
        'no_answer': 'Lo sentimos, nadie del equipo ha podido atender su llamada.',
    },
    'de': {
        'question': 'Wie können wir helfen? Drücken Sie 0, um mit dem Team zu sprechen.',
        'message': 'Bitte nennen Sie Ihr Anliegen und wie das Team Sie kontaktieren soll, oder drücken Sie 0, um mit dem Team zu sprechen.',
        'retry': 'Ich habe kein Anliegen gehört. Bitte sprechen Sie oder drücken Sie 0, um mit dem Team zu sprechen.',
        'unclear': 'Ich habe Sie nicht deutlich verstanden. Bitte wiederholen Sie Ihr Anliegen langsam oder drücken Sie 0, um mit dem Team zu sprechen.',
        'anything_else': 'Noch etwas?',
        'connecting': 'Wir verbinden Sie jetzt mit dem Team. Wenn niemand antworten kann, können Sie eine Nachricht hinterlassen.',
        'no_answer': 'Leider konnte niemand im Team Ihren Anruf annehmen.',
    },
}


def phone_prompt(reply, turn, config):
    """Build the same complete, validated prompt for preparation and delivery."""
    prompt = reply.rstrip()
    language = config['language']
    asks_question = prompt.endswith(('?', '؟', '？'))
    if turn + 1 == config['turn_limit']:
        warning = phone_copy(language, 'last_turn')
        return f'{warning} {prompt}' if asks_question else f'{prompt} {warning}'
    if turn == 1 and not asks_question:
        prompt += ' ' + phone_copy(language, 'anything_else')
    return prompt


def phone_pronunciation(text, language):
    if not language.startswith('en'):
        return text
    text = re.sub(r'\bV7\b', 'V Seven', text)
    text = re.sub(r'(?<!\w)(?:\+44|0)\d{10}\b', lambda m: ' '.join(m[0].replace('+44', '0')), text)
    return text


def draco_text(text, language):
    text = phone_pronunciation(text, language)
    def pounds(match):
        major, minor = int(match[1]), int(match[2] or 0)
        amount = f"{major} pound" + ('' if major == 1 else 's')
        if minor:
            amount += f" and {minor} " + ('penny' if minor == 1 else 'pence')
        return amount
    return re.sub(r'£(\d{1,6})(?:\.(\d{2}))?(?!\d|[,.]\d)', pounds, text) if language.startswith('en') else text


def standard_phone_sentences(language):
    """Fixed sentences spoken on every call. They never contain caller or business details."""
    code = language.split('-', 1)[0] if isinstance(language, str) else 'en'
    return frozenset(
        sentence
        for table in (_PHONE.get(code, {}), _HANDOVER.get(code, {}), PHONE_COURTESY if code == 'en' else {})
        for text in table.values() if '{' not in text
        for sentence in (text, *re.split(r'(?<=[.!?]) +', text))
    )


def phone_copy(language, key, *, handover=False):
    code = language.split('-', 1)[0] if isinstance(language, str) else 'en'
    if handover:
        table = _HANDOVER.get(code, _HANDOVER['en'])
        if key in table:
            return table[key]
    return _PHONE.get(code, _PHONE['en'])[key]
