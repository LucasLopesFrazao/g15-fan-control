"""Tiny translation layer: English source strings, Brazilian Portuguese table.

The language follows the usual locale variables (LANGUAGE, LC_ALL,
LC_MESSAGES, LANG). Set G15FAN_LANG=en or G15FAN_LANG=pt to force one.
To add a language, add a table to TRANSLATIONS keyed by its language code.
"""

import os

PT_BR = {
    "G15 Fan Control": "Ventoinhas G15",
    "Apply": "Aplicar",
    "Discard changes": "Descartar alterações",
    "Now": "Agora",
    "Thermal profile": "Perfil térmico",
    "Control service": "Serviço de controle",
    "unavailable": "indisponível",
    "running": "rodando",
    "stopped": "parado",
    "failed": "falhou",
    "unknown": "desconhecido",
    "CPU fan": "Ventoinha da CPU",
    "GPU fan": "Ventoinha da GPU",
    "General": "Geral",
    "Control the fans": "Controlar as ventoinhas",
    "Off = the BIOS decides on its own, as before":
        "Desligado = a BIOS decide sozinha, como antes",
    "Use the “custom” thermal profile": "Usar o perfil térmico “custom”",
    "Needed on some models for the boost to take effect. While on, it overrides "
    "GNOME's power mode.":
        "Necessário em alguns modelos para o boost ter efeito. Enquanto ligado, "
        "substitui o modo de energia do GNOME.",
    "Hysteresis (°C)": "Histerese (°C)",
    "How much the temperature must drop before slowing the fans down":
        "Quanto a temperatura precisa cair antes de reduzir a velocidade",
    "Drag the points · double-click adds · right-click removes. "
    "0% = BIOS curve, 100% = full speed.":
        "Arraste os pontos · duplo clique adiciona · botão direito remove. "
        "0% = curva da BIOS, 100% = velocidade máxima.",
    "Quiet": "Silencioso",
    "Balanced": "Equilibrado",
    "Aggressive": "Agressivo",
    "BIOS only (0%)": "Só BIOS (0%)",
    "Copy to the other fan": "Copiar para a outra ventoinha",
    "Sensor that drives this fan": "Sensor que controla esta ventoinha",
    "CPU temperature": "Temperatura da CPU",
    "GPU temperature": "Temperatura da GPU",
    "The hotter of CPU and GPU": "A maior entre CPU e GPU",
    "Invalid config, using defaults: {}": "Config inválida, usando padrão: {}",
    "Could not save: {}": "Erro ao salvar: {}",
    "No permission to save the configuration": "Sem permissão para salvar a configuração",
    "Curve applied": "Curva aplicada",
    "Curve copied": "Curva copiada",
    "alienware_wmi driver not found — nothing to control.":
        "Driver alienware_wmi não encontrado — não há o que controlar.",
    "The {} service is not running ({}). Run install.sh or start the service.":
        "O serviço {} não está rodando ({}). Rode o install.sh ou inicie o serviço.",
    "Start": "Iniciar",
    "boost {}%": "boost {}%",
    "now {}°C · curve {}%": "agora {}°C · curva {}%",
    "The firmware stopped responding to fan boost. The BIOS is "
    "controlling the fans; retrying in a few minutes.":
        "O firmware parou de responder ao boost. A BIOS está controlando as "
        "ventoinhas; nova tentativa em alguns minutos.",
    "Reset the firmware fan control": "Resetar o controle de ventoinhas do firmware",
    "Use it if the fans get stuck at one speed. The fans briefly "
    "switch to another thermal profile and back.":
        "Use se as ventoinhas travarem numa velocidade. Elas passam rapidamente "
        "por outro perfil térmico e voltam.",
    "Reset": "Resetar",
    "Reset requested; the fans settle in a few seconds":
        "Reset solicitado; as ventoinhas se ajustam em alguns segundos",
    "Read the GPU temperature from the NVIDIA driver":
        "Ler a temperatura da GPU pelo driver NVIDIA",
    "The firmware's GPU sensor can be wrong (e.g. stuck at 3 °C). "
    "Only queried while the GPU is already awake.":
        "O sensor de GPU do firmware pode estar errado (ex.: travado em 3 °C). "
        "Só é consultado quando a GPU já está acordada.",
    "Missing package python3-gi-cairo: sudo apt install python3-gi-cairo":
        "Falta o pacote python3-gi-cairo: sudo apt install python3-gi-cairo",
}

TRANSLATIONS = {"pt": PT_BR}


def detect_language():
    forced = os.environ.get("G15FAN_LANG")
    if forced:
        return forced.split("_")[0].lower()
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if value:
            # LANGUAGE may be a list like "pt_BR:en".
            return value.split(":")[0].split("_")[0].split(".")[0].lower()
    return "en"


_table = TRANSLATIONS.get(detect_language(), {})


def _(text):
    return _table.get(text, text)
