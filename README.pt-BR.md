# G15 Fan Control (Ventoinhas G15)

[![tests](https://github.com/LucasLopesFrazao/g15-fan-control/actions/workflows/tests.yml/badge.svg)](https://github.com/LucasLopesFrazao/g15-fan-control/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**[Read in English](README.md)**

Curva de ventoinhas personalizada no Linux para o **Dell G15** e outros
notebooks **Dell G / Alienware** que usam a interface de firmware AWCC. É o
equivalente, no Linux, dos controles de "Fan Boost" do Alienware Command
Center.

![screenshot](docs/screenshot.pt-BR.png)

Em muitos desses notebooks, o Linux deixa as ventoinhas na curva silenciosa
do firmware, a não ser que você troque para o modo *Desempenho*. Este projeto
adiciona um serviço (root) que comanda as ventoinhas por uma curva de
temperatura e um app GTK 4 para editar essa curva.

## Recursos

- Curva separada para a ventoinha da CPU e a da GPU. Cada uma pode seguir a
  temperatura da CPU, a da GPU ou a maior das duas.
- Editor de curva com arrastar e soltar, mostrando ao vivo temperatura, RPM e
  o boost aplicado.
- Presets: Silencioso, Equilibrado, Agressivo e Só BIOS.
- Histerese e descida suave, para as ventoinhas não ficarem "pulsando".
- Seguro por construção:
  - As ventoinhas nunca giram mais devagar do que a curva do firmware para o
    perfil térmico ativo.
  - Se nenhum sensor responder, vai para velocidade máxima.
  - Devolve o controle para a BIOS ao parar ou desinstalar.
- Lê a temperatura da GPU pelo driver NVIDIA quando o sensor do firmware
  está errado. Só consulta quando a GPU já está acordada, então nunca acorda
  uma dGPU ociosa.
- Um watchdog para uma falha do firmware: se as ventoinhas travarem numa
  velocidade enquanto a curva pede mais, ele reseta sozinho o controle de
  ventoinhas do firmware. Também há um botão **Resetar** para fazer isso à
  mão.
- Interface em inglês e português, conforme o idioma do sistema.

## Como funciona

O firmware não expõe controle direto de PWM. Desde o Linux 6.15, o driver
`alienware_wmi` expõe um valor de **fan boost** por ventoinha, de 0 a 255, em
`/sys/class/hwmon/hwmonN/fanM_boost`. A documentação do kernel descreve assim:

```
pwm = pwm_bios + (boost / 255) * (pwm_max - pwm_bios)
```

Então, na curva, **0% significa "exatamente o que a BIOS faria"** e **100%
significa velocidade máxima**. A curva define uma velocidade *mínima* por cima
do comportamento do firmware.

Em alguns modelos, o boost só tem efeito no perfil térmico `custom`. Por
padrão, o serviço muda para `custom` e mantém esse perfil. Quando ele para, o
perfil anterior volta, mesmo depois de um travamento: o perfil substituído
fica salvo em `/var/lib/g15-fan`. Lembre que o `custom` tem a própria curva
de ventoinha e os próprios limites de energia no firmware, que podem ser
diferentes do `balanced` / `performance`. Nesse caso, "0%" significa "a
curva do firmware no `custom`".

| Componente | O que faz |
|---|---|
| `g15-fan.service` (root) | A cada 2 s lê as temperaturas, interpola a curva e escreve `fanN_boost`. Se o firmware zerar o boost (por exemplo, depois de suspender), ele reaplica. |
| **Ventoinhas G15** (app) | Edita `/etc/g15-fan/config.json`. O serviço pega a mudança em até 2 s, sem precisar reiniciar. |

## Compatibilidade

| Modelo | Distro / kernel | Status |
|---|---|---|
| Dell G15 5515 (Ryzen) | Ubuntu 24.04, Linux 7.0 | ✅ funciona |

Outros Dell série G e Alienware cujo driver `alienware_wmi` exponha
`fan*_boost` devem funcionar também.
[Conte se o seu modelo funciona](https://github.com/LucasLopesFrazao/g15-fan-control/issues/new?template=new_model.yml),
funcionando ou não.

**Veja se o seu notebook é suportado:**

```sh
grep -l alienware_wmi /sys/class/hwmon/hwmon*/name   # precisa mostrar um caminho
ls /sys/class/hwmon/hwmon*/fan*_boost                # precisa listar fan1_boost, fan2_boost…
uname -r                                             # 6.15 ou mais novo
```

Se esses arquivos não existirem, o kernel é antigo demais ou o modelo não
suporta a interface AWCC de ventoinhas. No Ubuntu 24.04 LTS, o kernel HWE
(`linux-generic-hwe-24.04`) já é novo o suficiente.

## Instalação

Requisitos: distro com systemd, Python 3.10 ou mais novo, GTK 4 e libadwaita
1.4 ou mais nova (Ubuntu 24.04 ou mais novo, Fedora 39 ou mais novo, etc.). O
instalador instala os pacotes necessários com `apt`. Em outras distros,
instale antes os equivalentes de `python3-gi`, `python3-gi-cairo`,
`gir1.2-gtk-4.0` e `gir1.2-adw-1`.

```sh
git clone https://github.com/LucasLopesFrazao/g15-fan-control.git
cd g15-fan-control
sudo ./install.sh
```

Depois, abra **Ventoinhas G15** no menu de aplicativos ou rode `g15-fan-gui`.

O instalador:

- copia o programa para `/opt/g15-fan`
- cria `/etc/g15-fan/config.json`, de propriedade do seu usuário, para o app
  salvar sem pedir senha
- instala o atalho no menu e o comando `g15-fan-gui`
- ativa e inicia o `g15-fan.service`

Para atualizar, rode `git pull && sudo ./install.sh` de novo. A sua config é
mantida.

### Depois de formatar o notebook

```sh
sudo apt install git
git clone https://github.com/LucasLopesFrazao/g15-fan-control.git
cd g15-fan-control && sudo ./install.sh
```

Para guardar a sua curva, faça antes uma cópia de `/etc/g15-fan/config.json`.
Depois de reinstalar, copie de volta com
`sudo cp config.json /etc/g15-fan/config.json`. O serviço pega o arquivo
sozinho.

## Uso

- **Arraste** os pontos para mudar a curva. **Duplo clique** adiciona um
  ponto e o **botão direito** remove.
- Clique em **Aplicar** para salvar. O serviço usa a nova curva em até 2
  segundos.
- **Controlar as ventoinhas** desligado: a BIOS volta a decidir tudo, como
  antes.
- **Usar o perfil térmico "custom"**: necessário em alguns modelos. Enquanto
  estiver ligado, o seletor de modo de energia do GNOME fica sem efeito.
  Desligue se preferir usar os modos do GNOME; aí o boost pode ter menos
  efeito ou nenhum.

## Arquivo de configuração

`/etc/g15-fan/config.json`. O app grava esse arquivo, mas você também pode
editar à mão:

```json
{
  "enabled": true,
  "set_custom_profile": true,
  "interval": 2.0,
  "hysteresis": 3,
  "gpu_temp_source": "auto",
  "reset_request": 0,
  "fans": {
    "1": { "sensor": "cpu", "curve": [[35, 0], [50, 15], [65, 35], [75, 60], [85, 100]] },
    "2": { "sensor": "gpu", "curve": [[35, 0], [50, 15], [65, 35], [75, 60], [85, 100]] }
  }
}
```

| Chave | Significado |
|---|---|
| `enabled` | `false` devolve as ventoinhas para a BIOS. |
| `set_custom_profile` | Muda para o perfil `custom` e mantém enquanto o serviço roda. |
| `interval` | Segundos entre atualizações (0,5 a 10). |
| `hysteresis` | Quantos °C a temperatura precisa cair antes de reduzir a velocidade (0 a 15). |
| `reset_request` | Mudar este número reseta uma vez o controle de ventoinhas do firmware. É o que o botão **Resetar** do app faz. |
| `gpu_temp_source` | `auto`: lê a temperatura da GPU pelo driver NVIDIA enquanto a GPU está acordada e usa o sensor do firmware no resto do tempo. `firmware`: sempre usa o sensor do firmware. |
| `fans.N.sensor` | `cpu`, `gpu` ou `max` (a maior das duas). |
| `fans.N.curve` | Até 10 pontos `[temperatura °C, boost %]`, de 20 a 100 °C. |

Valores inválidos são limitados ou trocados pelo padrão. Um arquivo quebrado
é ignorado, e a última config válida continua ativa.

## Problemas comuns

```sh
systemctl status g15-fan           # está rodando?
journalctl -u g15-fan -b -f        # log ao vivo
sudo systemctl restart g15-fan     # reiniciar
sudo systemctl stop g15-fan        # devolver para a BIOS (até o próximo boot)
```

- **"Falta o pacote python3-gi-cairo"**: rode `sudo apt install python3-gi-cairo`.
- **O log do serviço diz que o hwmon não foi encontrado**: veja
  [Compatibilidade](#compatibilidade). O serviço tenta de novo a cada 5 s,
  caso o driver carregue mais tarde.
- **As ventoinhas não reagem à curva**: confira se "Usar o perfil térmico
  custom" está ligado e se a linha *Perfil térmico* no app mostra `custom`.
- **As ventoinhas travam numa velocidade**: no G15 5515, o firmware pode
  parar de obedecer o boost, com o RPM congelado (visto em 3600/800 RPM com a
  CPU a 82 °C). Trocar de perfil térmico e voltar resolve. O serviço faz isso
  sozinho quando o RPM fica congelado por 20 s, bem abaixo do que o boost
  pede. Depois de 3 resets seguidos sem efeito, ele deixa a BIOS controlar
  por 10 minutos e o app mostra um aviso. Você também pode clicar em
  **Resetar** no app. O log mostra linhas `watchdog:` quando isso acontece.
- **A GPU aparece com 3 °C (também no `sensors`)**: o sensor de GPU do
  firmware fica travado em alguns modelos, entre eles o G15 5515. O app
  ignora leituras abaixo de 15 °C e lê o valor real pelo driver NVIDIA
  (`nvidia-smi`), mostrado como "(NVIDIA)". Se a GPU estiver dormindo ou não
  houver `nvidia-smi`, a ventoinha da GPU segue a temperatura da CPU,
  mostrado como "(CPU)". O `sensors` continua mostrando 3 °C porque lê o
  firmware direto.
- **O modo de energia do GNOME volta sozinho**: é esperado enquanto a opção
  do perfil custom está ligada. Desligue para usar os modos do GNOME.

## Desinstalar

```sh
sudo ./uninstall.sh          # mantém /etc/g15-fan/config.json
sudo ./uninstall.sh --purge  # apaga a config também
```

Ao parar, o serviço zera o boost de todas as ventoinhas e restaura o perfil
térmico que você usava antes.

## Desenvolvimento

```sh
python3 -m unittest discover -s tests -v                        # usa um /sys falso, não precisa do hardware
PYTHONPATH=. python3 -m g15fan.gui                              # roda o app a partir do clone
G15FAN_LANG=en PYTHONPATH=. python3 -m g15fan.gui               # força um idioma
```

Para rodar o daemon a partir do clone no hardware de verdade, pare antes o
serviço instalado (`sudo systemctl stop g15-fan`), senão os dois brigam:

```sh
sudo G15FAN_CONFIG=/tmp/test.json PYTHONPATH=. python3 -m g15fan.daemon
```

Veja também o [CONTRIBUTING.md](CONTRIBUTING.md).

## Segurança

- Só o daemon roda como root. Além do sysfs, o único programa que ele
  executa é o `nvidia-smi`, no máximo a cada 10 s e só com a GPU acordada.
- O daemon lê um único arquivo de config, do seu usuário, dentro de um
  diretório do root. Recusa symlinks, FIFOs,
  dispositivos e arquivos maiores que 64 KiB, e valida e limita cada valor.
- O app roda como o seu usuário. Lê os sensores do sysfs, que qualquer
  usuário pode ler, e o arquivo de status do daemon em `/run/g15-fan`, e
  escreve o arquivo de config. Ele só pede senha (via
  `pkexec`) em dois casos: para criar o arquivo de config quando ele não
  existe, e para iniciar o serviço pelo aviso no topo.
- A unit do systemd usa `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp` e
  `NoNewPrivileges`.

## Aviso

Este projeto não é oficial e não tem ligação com a Dell ou a Alienware. Ele
usa só a interface que o driver oficial do kernel Linux já expõe. O uso é por
sua conta e risco; veja a [licença](LICENSE).

## Licença

[MIT](LICENSE)
