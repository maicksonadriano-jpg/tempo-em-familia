"""'Meu tempo': mostra para a criança quanto tempo ainda resta hoje."""

import json
import os
import pwd
import subprocess
import sys
import time

from . import RUN_DIR
from .policy import fmt_duration


def summary(user):
    path = os.path.join(RUN_DIR, "%s.json" % user)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return "Sem restrições ativas para esta conta."
    if time.time() - data.get("updated", 0) > 120:
        return "O serviço de controle dos pais não está respondendo."
    lines = []
    if "allowed" not in data:
        lines.append("Sem restrições de tempo para esta conta.")
    elif not data["allowed"]:
        lines.append(data.get("message") or "Tempo esgotado.")
    elif data.get("remaining") is None:
        lines.append("Tempo de uso ilimitado hoje.")
    else:
        lines.append("Tempo restante hoje: %s" % fmt_duration(data["remaining"]))
    for name, s in sorted(data.get("apps", {}).items()):
        if not s["allowed"]:
            lines.append("• %s: indisponível" % name)
        elif s.get("remaining") is not None:
            lines.append("• %s: %s restantes" % (name, fmt_duration(s["remaining"])))
    return "\n".join(lines)


def main():
    user = pwd.getpwuid(os.getuid()).pw_name
    text = summary(user)
    if "--notify" in sys.argv:
        subprocess.call(["notify-send", "-a", "Tempo em Família", "-i", "tempo-em-familia",
                         "Meu tempo de uso", text])
    else:
        print(text)
    return 0
