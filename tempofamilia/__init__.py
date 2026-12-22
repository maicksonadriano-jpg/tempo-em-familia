"""Tempo em Família - controle parental para Linux Mint."""

__version__ = "1.0.0"

import os

CONFIG_DIR = os.environ.get("TEMPOFAMILIA_CONFIG_DIR", "/etc/tempo-em-familia")
DATA_DIR = os.environ.get("TEMPOFAMILIA_DATA_DIR", "/var/lib/tempo-em-familia")
RUN_DIR = os.environ.get("TEMPOFAMILIA_RUN_DIR", "/run/tempo-em-familia")
ADMIN_GROUP = "tempofamilia-admin"
KIDS_GROUP = "tempofamilia-criancas"

CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DB_PATH = os.path.join(DATA_DIR, "usage.db")

WEEKDAYS = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
WEEKDAYS_SHORT = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
