"""Mises en forme communes aux modèles et aux messages."""


def hours_label(hours):
    """Une durée comme on la dit : 1 h, 1 h 30."""
    whole, minutes = divmod(round(hours * 60), 60)
    return '%d h %02d' % (whole, minutes) if minutes else '%d h' % whole
