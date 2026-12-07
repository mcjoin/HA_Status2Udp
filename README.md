# Status2UDP (Loxone)

Home-Assistant-Integration, die Zustandsänderungen ausgewählter Entitäten per **UDP an einen Loxone Miniserver** sendet – ohne eine einzige Automation. Dazu erzeugt sie eine **Importvorlage für Loxone Config** (virtueller UDP-Eingang mit allen Befehlen).

## Funktionen

- Einrichtung über die UI: 1. Entitäten auswählen, 2. Miniserver konfigurieren
- Entitäten und Miniserver-Einstellungen jederzeit über **Konfigurieren** änderbar
- Ein/Aus-Zustände → `1`/`0`, numerische Zustände → Zahl (Punkt als Dezimaltrennzeichen)
- `unavailable`/`unknown` und nicht-numerische Zustände werden nicht gesendet (Loxone behält den letzten Wert)
- **Nur Änderungen:** Ein Wert wird nur gesendet, wenn er sich vom zuletzt gesendeten Wert unterscheidet. Der letzte Wert je Entität wird gespeichert, auch über Neustarts von Home Assistant hinweg (`on → unavailable → on` sendet also nichts erneut). Beim Start werden nur Werte gesendet, die sich in der Zwischenzeit geändert haben.
- **Pro Entität steuerbar** (siehe unten): Senden an/aus, eigenes Wiederholungsintervall, Status manuell senden
- Download einer **VIU_*.xml** für *Virtueller UDP Eingang → Vorlage importieren* in Loxone Config
- Mehrere Miniserver = mehrere Einträge der Integration

## Installation (HACS)

1. HACS → ⋮ → **Benutzerdefinierte Repositories** → URL dieses Repositories, Kategorie **Integration**
2. „Status2UDP (Loxone)“ installieren und Home Assistant neu starten
3. Einstellungen → Geräte & Dienste → **Integration hinzufügen** → „Status2UDP (Loxone)“

Manuell: Ordner `custom_components/status2udp` nach `<config>/custom_components/` kopieren.

## Nachrichtenformat

Jede Änderung wird als eigenes UDP-Paket gesendet:

```
<Präfix><entity_id>=<Wert>
ha/sensor.wohnzimmer_temperatur=21.5
ha/binary_sensor.haustuer=1
```

Das Präfix (Standard `ha/`) verhindert, dass sich Befehlserkennungen überschneiden (z. B. `sensor.x` ist in `binary_sensor.x` enthalten).

| HA-Zustand | gesendet |
|---|---|
| `on`, `true`, `home`, `open`, `locked`, `detected`, `playing`, `active` | `1` |
| `off`, `false`, `not_home`, `closed`, `unlocked`, `clear`, `idle`, `paused`, `inactive` | `0` |
| Zahl, z. B. `21.50` | `21.5` |
| `unavailable`, `unknown`, sonstiger Text | – (nicht gesendet) |

## Steuer-Entitäten pro Entität

Die Integration legt ein Gerät für den Miniserver an. Darin gibt es für jede weitergeleitete Entität:

| Entität | Funktion |
|---|---|
| Schalter **„<Name> senden“** | Aus: Änderungen dieser Entität werden nicht gesendet. Beim Wiedereinschalten wird der aktuelle Wert gesendet, falls er sich vom zuletzt gesendeten unterscheidet. |
| Zahl **„<Name> Wiederholungsintervall“** | Sendet den Wert alle N Sekunden, auch unverändert (z. B. damit nach einem Neustart des Miniservers alles wieder da ist). `0` = aus (Standard). |
| Button **„<Name> jetzt senden“** | Sendet den aktuellen Wert sofort, auch wenn er unverändert ist oder das Senden ausgeschaltet ist. |

Die Einstellungen bleiben über Neustarts erhalten. Das frühere globale Wiederholungsintervall gibt es nicht mehr; ein dort eingestellter Wert wird als Startwert für die Entitäten übernommen.

## Aktionen (für Automationen und Skripte)

Für berechnete Zustände, zu denen es keine Entität gibt, bietet die Integration drei Aktionen. Sie senden **immer** (auch wenn der Wert gleich bleibt) im selben Format `<Präfix><Name>=<Wert>`:

| Aktion | sendet |
|---|---|
| `status2udp.send_switch` | `1` (state: an) bzw. `0` (state: aus) |
| `status2udp.send_pulse` | `1`, wartet `duration` ms (Standard 500), dann `0` |
| `status2udp.send_value` | beliebigen Wert, z. B. aus einem Template |

`config_entry_id` (Miniserver) ist nur nötig, wenn mehrere Miniserver eingerichtet sind. Der Name darf kein `=`, `\` oder Leerzeichen enthalten.

```yaml
actions:
  - action: status2udp.send_switch
    data:
      name: anwesend
      state: "{{ is_state('person.anna', 'home') or is_state('person.ben', 'home') }}"
  - action: status2udp.send_pulse
    data:
      name: klingel
      duration: 300
  - action: status2udp.send_value
    data:
      name: pv_ueberschuss
      value: "{{ (states('sensor.pv_leistung') | float(0) - states('sensor.verbrauch') | float(0)) | round(1) }}"
```

In Loxone Config dafür im virtuellen UDP-Eingang je Name einen Befehl mit Befehlserkennung `ha/<Name>=\v` anlegen (z. B. `ha/klingel=\v`, digital). Diese Befehle stehen nicht in der Importvorlage.

## Loxone-Vorlage

Einstellungen → Geräte & Dienste → Status2UDP → **Konfigurieren** → **Loxone-Importvorlage herunterladen**.

Der Link ist 30 Minuten gültig. In Loxone Config: *Virtuelle Eingänge* markieren → *Virtueller UDP Eingang* → *Vorlage importieren* → Datei wählen. Die Vorlage enthält:

- UDP-Port wie in der Integration eingestellt
- pro Entität einen Befehl mit Befehlserkennung `ha/<entity_id>=\v`
- digital/analog anhand des aktuellen Zustands, Einheit aus `unit_of_measurement`
- Name der Entität als Bezeichnung, `entity_id` als Kommentar

Nach Änderungen an der Entitätsauswahl oder dem Präfix die Vorlage erneut herunterladen und importieren.

## Entwicklung

```
pip install -r requirements_test.txt
pytest
```

Die Tests mit Home Assistant laufen nur unter Linux/macOS (bzw. in Docker/WSL).
