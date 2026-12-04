"""以标准名称关联译文，协议标识、位掩码和原始告警不翻译。"""

FAULT_COPY = {
    "en": {
        "labels": {
            "现场排查": "Inspect on site",
            "需带备件": "Bring spare parts",
            "无需备件": "No spares needed",
            "硬件本体故障": "Equipment hardware fault",
            "单桩网络通信异常": "Network fault at one charger",
            "场站级共因异常": "Cause shared across the site",
            "额定参数配置偏差": "Rated parameter mismatch",
            "固件版本或协议批次异常": "Firmware or protocol batch issue",
            "证据不足/未知原因": "Insufficient evidence or unknown cause",
        },
        "unknown_fault": "Unlisted fault code",
        "unknown_stop": "Unlisted stop code",
        "code": "original code",
        "units": [
            "s",
            "min",
            "h",
            "d",
        ],
        "approx": "about",
        "entries": {
            "急停按钮动作故障": [
                "Emergency stop activated",
                (
                    "Ask site staff why the emergency stop was pressed. Once the area is "
                    "safe, reset the button as directed in the equipment manual."
                ),
            ],
            "无可用整流模块": [
                "No rectifier module available",
                (
                    "Bring a matching rectifier module. Have a qualified technician check "
                    "the AC input, upstream breaker and module communications before "
                    "replacing it."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "Emergency stop switch or circuit fault",
                (
                    "Have a qualified technician check the emergency stop switch and look "
                    "for loose wiring in its control circuit."
                ),
            ],
            "电表通信故障": [
                "Meter communication lost",
                (
                    "Have maintenance check the RS485 wiring between the meter and the main "
                    "control board. Replace the meter if necessary."
                ),
            ],
            "读卡器通信故障": [
                "Card reader communication lost",
                (
                    "Check whether charging by QR code still works. If card access is "
                    "needed, check the ribbon cable or replace the reader board."
                ),
            ],
            "屏幕通信故障": [
                "Display communication lost",
                (
                    "Have maintenance inspect the display ribbon cable and replace the "
                    "display assembly if needed."
                ),
            ],
            "直流接触器故障（粘连/拒动）": [
                "DC contactor stuck or not operating",
                (
                    "Do not force the unit back into service. Have a qualified technician "
                    "inspect the DC contactor and replace it if the contacts are burnt or "
                    "welded."
                ),
            ],
            "绝缘检测故障/告警": [
                "Insulation monitoring fault or warning",
                (
                    "Check whether one or several vehicles trigger the warning. If several "
                    "do, inspect the charging cable for damage or moisture and check the "
                    "insulation monitor."
                ),
            ],
            "急停/门禁开关打开": [
                "Emergency stop or door interlock open",
                (
                    "Ask site staff to confirm the area is safe and latch the cabinet door. "
                    "If the warning persists, inspect the magnetic door switch."
                ),
            ],
            "充电枪温度过高告警": [
                "Charging connector overheating",
                (
                    "Have maintenance check for blackened contacts, worn pins and "
                    "inadequate cable cooling. Replace the cable if necessary."
                ),
            ],
            "桩体内部过温告警": [
                "Charger enclosure overheating",
                ("Check that the cooling fan is running and remove dust and lint obstructing the filter."),
            ],
            "电池反接/BMS通信异常": [
                "Reversed battery polarity or BMS communication fault",
                (
                    "Use the vehicle logs to check the handshake and auxiliary supply. "
                    "Inspect pins CC1/S+/S- on the connector for recession or oxidation."
                ),
            ],
            "接地故障/PE线异常": [
                "Ground fault or protective earth connection fault",
                (
                    "Have a licensed electrician check the distribution board for a loose "
                    "PE connection and test whether earth resistance exceeds the limit."
                ),
            ],
            "交流输入过压/欠压保护": [
                "AC input overvoltage or undervoltage protection",
                (
                    "Leave the enclosure closed. Have an electrician measure the incoming "
                    "voltage at the board during the evening peak, check fluctuations and "
                    "contact the utility."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "Missing AC phase or internal bus fault",
                (
                    "Have an electrician check all three phases at the site's main "
                    "distribution board and inspect the neutral connection for looseness."
                ),
            ],
            "充电枪电子锁故障": [
                "Charging connector lock fault",
                (
                    "Check for a jammed lock motor or damaged microswitch. Replace the "
                    "connector assembly if needed."
                ),
            ],
            "车桩通信握手失败": [
                "Vehicle-to-charger handshake failed",
                (
                    "Inspect the CP/CC signal pins for wear or water ingress and check that "
                    "the mechanical latch is intact."
                ),
            ],
            "接地/漏电保护异常": [
                "Earth or residual-current protection fault",
                (
                    "Have an electrician check the site earthing and the condition of the "
                    "charging cable insulation."
                ),
            ],
            "设备过温保护": [
                "Overtemperature protection active",
                (
                    "Clear the cooling passages, check that the fans run and test the "
                    "temperature sensor in the connector."
                ),
            ],
            "桩端内部控制/硬件异常": [
                "Internal charger control or hardware fault",
                (
                    "Compare firmware versions first. If just one charger continues to "
                    "report the fault, inspect its main board and power modules."
                ),
            ],
            "本地白名单/其他协议告警": [
                "Local authorization list or other protocol warning",
                (
                    "Check that the authorization settings sent by the backend are "
                    "compatible with the installed firmware."
                ),
            ],
            "输出过流保护": [
                "Output overcurrent protection",
                (
                    "Compare the rated current in the asset register with the measured "
                    "output. Check for a configuration error or a power module that is no "
                    "longer regulating current."
                ),
            ],
            "输入/输出电压异常": [
                "Abnormal input or output voltage",
                (
                    "Have an electrician check the site's supply quality, looking for "
                    "voltage dips or surges during peak demand."
                ),
            ],
            "计量电表故障": [
                "Billing meter fault",
                ("Check both meter communications and readings. Repair or replace the meter if needed."),
            ],
            "功率开关/接触器故障": [
                "Power switch or contactor fault",
                (
                    "Bring the appropriate switching component. Have a qualified technician "
                    "check the main relay or contactor for welded contacts or failure to "
                    "operate."
                ),
            ],
            "物联网无线信号弱": [
                "Weak cellular signal",
                (
                    "Compare signal strength across the site. Check the 4G antenna "
                    "connection and the SIM data allowance, and fit an external antenna if "
                    "needed."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                "Control pilot fault or AC earth self-test warning",
                (
                    "Have an electrician check for a loose PE connection at the "
                    "distribution board first, then inspect the connector for moisture or "
                    "oxidation."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Start handshake timed out: plug not seated or vehicle unresponsive"),
                ("Inspect the latch and pins for wear or dirt. Ask the driver to seat the connector fully."),
            ],
            "充电异常中止（无电流输出）": [
                "Charging stopped with no output current",
                (
                    "First rule out the vehicle refusing to draw current. If the same "
                    "connector repeatedly supplies no current, check the contactor for "
                    "burnt contacts."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Backend link lost or platform stopped charging after a heartbeat timeout"),
                (
                    "Compare the outage interval with the stop time. Check the cellular "
                    "signal and antenna connection."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Session interrupted by an emergency stop",
                (
                    "Find out why the emergency stop was pressed. Ask site staff to reset "
                    "it only after confirming it is safe."
                ),
            ],
            "绝缘异常导致订单中止": [
                "Session interrupted by an insulation fault",
                (
                    "Check the charging cable for damaged insulation and rule out an "
                    "insulation fault specific to the vehicle."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "Session interrupted by an internal charger fault",
                (
                    "Use the simultaneous charger alarms to distinguish a module fault, a "
                    "contactor problem or overheating before preparing spare parts."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Vehicle disconnected unexpectedly during charging",
                (
                    "Confirm whether someone unplugged the vehicle. Check for a loose or "
                    "broken latch that could have interrupted the pilot signal."
                ),
            ],
            "场站突发停电导致订单中止": [
                "Session interrupted by a site power outage",
                (
                    "Check whether other chargers lost power at the same time. Confirm "
                    "restoration with the property manager or electricity supplier."
                ),
            ],
            "设备异常重启导致订单中止": [
                "Session interrupted by an unexpected charger restart",
                (
                    "Check for repeated unexpected restarts in the same firmware batch and "
                    "test the stability of the internal auxiliary supply."
                ),
            ],
        },
    },
    "zh-Hant": {
        "labels": {
            "现场排查": "現場排查",
            "需带备件": "需帶備件",
            "无需备件": "無需備件",
            "硬件本体故障": "硬體本身故障",
            "单桩网络通信异常": "單樁網路通訊異常",
            "场站级共因异常": "場站共同因素異常",
            "额定参数配置偏差": "額定引數設定偏差",
            "固件版本或协议批次异常": "韌體版本或協定批次異常",
            "证据不足/未知原因": "證據不足／原因不明",
        },
        "unknown_fault": "未收錄的故障碼",
        "unknown_stop": "未收錄的停機碼",
        "code": "原始程式碼",
        "units": [
            "秒",
            "分鐘",
            "小時",
            "天",
        ],
        "approx": "約",
        "entries": {
            "急停按钮动作故障": [
                "急停按鈕動作故障",
                ("聯絡現場人員先確認急停原因與現場安全，再按裝置說明旋轉復位急停按鈕。"),
            ],
            "无可用整流模块": [
                "無可用整流模組",
                ("攜帶同型號整流模組，請專業人員檢查交流輸入、上游斷路器和模組通訊後再更換。"),
            ],
            "急停按钮故障（备用/回路异常）": [
                "急停按鈕故障（備用/迴路異常）",
                "請專業人員檢查急停開關及內部控制迴路接線是否鬆動。",
            ],
            "电表通信故障": [
                "電錶通訊故障",
                ("請檢修人員檢查計量電錶與主控板之間的 RS485 接線，必要時更換電錶。"),
            ],
            "读卡器通信故障": [
                "讀卡器通訊故障",
                ("先確認掃碼充電是否可用；需要刷卡時檢查讀卡器排線或更換刷卡板。"),
            ],
            "屏幕通信故障": [
                "螢幕通訊故障",
                "請檢修人員排查螢幕排線，必要時更換螢幕總成。",
            ],
            "直流接触器故障（粘连/拒动）": [
                "直流接觸器故障（粘連/拒動）",
                ("嚴禁強行帶病執行，請專業人員檢查並更換燒蝕或粘連的直流接觸器。"),
            ],
            "绝缘检测故障/告警": [
                "絕緣檢測故障/告警",
                ("區分單車與多車報錯；多車均報錯時，請檢查充電槍線是否破損受潮及絕緣檢測模組。"),
            ],
            "急停/门禁开关打开": [
                "急停/門禁開關開啟",
                ("聯絡現場人員確認安全並鎖緊櫃門，仍報錯時檢查門磁開關。"),
            ],
            "充电枪温度过高告警": [
                "充電槍溫度過高告警",
                ("請檢修人員檢查充電槍接頭是否燒灼發黑、針腳老化及充電槍線冷卻情況，必要時更換充電槍線。"),
            ],
            "桩体内部过温告警": [
                "樁體內部過溫告警",
                "檢查散熱風扇是否停轉，清理堵塞防塵網的灰塵和柳絮。",
            ],
            "电池反接/BMS通信异常": [
                "電池反接/BMS通訊異常",
                ("結合車輛記錄核查車樁握手和輔助電源，請檢查充電槍接頭 CC1/S+/S- 通訊針腳是否縮針或氧化。"),
            ],
            "接地故障/PE线异常": [
                "接地故障/PE線異常",
                ("請持證電工檢查配電箱 PE 接地線是否接觸不良、接地電阻是否超標。"),
            ],
            "交流输入过压/欠压保护": [
                "交流輸入過壓/欠壓保護",
                ("暫不拆機，請電工測量晚間用電高峰配電箱輸入電壓，檢查電壓波動並聯系供電部門。"),
            ],
            "交流输入缺相/内部总线异常": [
                "交流輸入缺相/內部匯流排異常",
                ("請電工排查場站總配電箱三相輸入是否缺相、零線是否鬆動。"),
            ],
            "充电枪电子锁故障": [
                "充電槍電子鎖故障",
                ("檢查充電槍接頭電子鎖電機是否卡滯、微動開關是否損壞，必要時更換充電槍接頭總成。"),
            ],
            "车桩通信握手失败": [
                "車樁通訊握手失敗",
                ("檢查充電槍接頭 CP/CC 訊號針腳是否磨損或進水、機械卡扣是否斷裂。"),
            ],
            "接地/漏电保护异常": [
                "接地/漏電保護異常",
                ("請電工檢查場站配電系統接地是否可靠、充電槍線絕緣層是否完好。"),
            ],
            "设备过温保护": [
                "裝置過溫保護",
                ("清理散熱風道，檢查風扇是否運轉、充電槍接頭溫感探頭是否異常。"),
            ],
            "桩端内部控制/硬件异常": [
                "樁端內部控制/硬體異常",
                ("先比對韌體版本；單樁持續報錯時，檢修主控板和功率模組。"),
            ],
            "本地白名单/其他协议告警": [
                "本地白名單/其他協議告警",
                "核查後臺下發的鑑權配置與當前韌體版本是否相容。",
            ],
            "输出过流保护": [
                "輸出過流保護",
                ("比對臺賬額定電流與實際輸出電流，排查配置偏差或功率模組失控。"),
            ],
            "输入/输出电压异常": [
                "輸入/輸出電壓異常",
                "請電工核查場站供電質量，關注高峰期電壓跌落或過壓。",
            ],
            "计量电表故障": [
                "計量電錶故障",
                "檢查電錶通訊和計量是否正常，必要時檢修或更換電錶。",
            ],
            "功率开关/接触器故障": [
                "功率開關/接觸器故障",
                ("請專業人員檢查主迴路繼電器或接觸器是否粘連或拒動，攜帶對應開關器件。"),
            ],
            "物联网无线信号弱": [
                "物聯網無線訊號弱",
                ("與同站裝置比對訊號，檢查 4G 天線連線和物聯網絡卡流量，必要時加裝外接天線。"),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                "CP 控制導引異常/交流接地自檢告警",
                ("請電工優先檢查配電箱 PE 接地線是否鬆動接觸不良，再檢查充電槍接頭是否受潮氧化。"),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                "啟動充電握手超時（插槍未到位/車端未響應）",
                ("優先檢查充電槍接頭機械鎖釦、插針是否磨損或髒汙，提醒車主插緊充電槍接頭。"),
            ],
            "充电异常中止（无电流输出）": [
                "充電異常中止（無電流輸出）",
                ("先排除車輛拒絕受電；同一槍口反覆無流時，檢查接觸器觸點是否燒蝕。"),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                "後臺通訊中斷/平臺主動心跳超時停機",
                ("核對掉線時段與停機時刻，檢查物聯網絡卡訊號與天線連線。"),
            ],
            "急停按钮按下导致订单中止": [
                "急停按鈕按下導致訂單中止",
                "核實急停原因，確認安全後請現場人員復位急停開關。",
            ],
            "绝缘异常导致订单中止": [
                "絕緣異常導致訂單中止",
                "檢查充電槍線絕緣是否破損，並排除特定車輛的絕緣故障。",
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "樁端內部故障（模組/接觸器/過溫）中止",
                "結合同一時刻的裝置告警確定異常部件，再準備備件。",
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "充電中車輛端意外斷開（拔槍/導引丟失）",
                ("確認是否主動拔槍，檢查充電槍接頭鎖止卡扣是否因鬆動、斷裂而失去導引訊號。"),
            ],
            "场站突发停电导致订单中止": [
                "場站突發停電導致訂單中止",
                ("核對同站是否同時掉電，聯絡場站管理單位或供電部門確認供電恢復情況。"),
            ],
            "设备异常重启导致订单中止": [
                "裝置異常重啟導致訂單中止",
                ("排查該批韌體是否異常重啟，並檢查內部輔助電源是否穩定。"),
            ],
        },
    },
    "de": {
        "labels": {
            "现场排查": "Vor Ort prüfen",
            "需带备件": "Ersatzteile mitbringen",
            "无需备件": "Keine Ersatzteile nötig",
            "硬件本体故障": "Hardwaredefekt am Gerät",
            "单桩网络通信异常": "Netzwerkstörung an einer Ladesäule",
            "场站级共因异常": "Gemeinsame Störungsursache am Standort",
            "额定参数配置偏差": "Abweichende Nennwerteinstellung",
            "固件版本或协议批次异常": "Störung einer Firmware- oder Protokollserie",
            "证据不足/未知原因": "Ursache nicht ausreichend belegt",
        },
        "unknown_fault": "Nicht erfasster Fehlercode",
        "unknown_stop": "Nicht erfasster Abbruchcode",
        "code": "Originalcode",
        "units": [
            "s",
            "min",
            "h",
            "d",
        ],
        "approx": "ca.",
        "entries": {
            "急停按钮动作故障": [
                "Not-Halt ausgelöst",
                (
                    "Vor Ort klären, warum der Not-Halt betätigt wurde. Erst wenn keine "
                    "Gefahr mehr besteht, den Taster gemäß Geräteanleitung durch Drehen "
                    "entriegeln."
                ),
            ],
            "无可用整流模块": [
                "Kein Gleichrichtermodul verfügbar",
                (
                    "Ein baugleiches Modul mitnehmen. Vor dem Austausch durch eine "
                    "Fachkraft Wechselstromeinspeisung, vorgeschalteten "
                    "Leitungsschutzschalter und Modulkommunikation prüfen lassen."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "Störung im Not-Halt-Kreis",
                (
                    "Eine Fachkraft sollte den Not-Halt-Schalter und die Verdrahtung des "
                    "Steuerkreises auf lose Anschlüsse prüfen."
                ),
            ],
            "电表通信故障": [
                "Kommunikation mit dem Zähler gestört",
                (
                    "Die RS485-Verbindung zwischen Zähler und Hauptsteuerplatine durch den "
                    "Service prüfen lassen. Den Zähler bei Bedarf ersetzen."
                ),
            ],
            "读卡器通信故障": [
                "Verbindung zum Kartenleser gestört",
                (
                    "Zuerst klären, ob das Laden per QR-Code funktioniert. Wird der "
                    "Kartenleser benötigt, Flachbandkabel prüfen und gegebenenfalls die "
                    "Leserplatine ersetzen."
                ),
            ],
            "屏幕通信故障": [
                "Verbindung zum Display gestört",
                (
                    "Das Flachbandkabel des Displays durch den Service prüfen lassen. Falls "
                    "erforderlich, die Displayeinheit austauschen."
                ),
            ],
            "直流接触器故障（粘连/拒动）": [
                "Gleichstromschütz klebt oder schaltet nicht",
                (
                    "Keinen Weiterbetrieb erzwingen. Eine Fachkraft muss das DC-Schütz "
                    "prüfen und es bei verbrannten oder verschweißten Kontakten ersetzen."
                ),
            ],
            "绝缘检测故障/告警": [
                "Störung oder Warnung der Isolationsüberwachung",
                (
                    "Feststellen, ob die Meldung bei einem oder mehreren Fahrzeugen "
                    "auftritt. Bei mehreren Fahrzeugen das Ladekabel auf Schäden und "
                    "Feuchtigkeit prüfen sowie die Isolationsüberwachung kontrollieren."
                ),
            ],
            "急停/门禁开关打开": [
                "Not-Halt-Kreis oder Türkontakt offen",
                (
                    "Vor Ort die Sicherheit bestätigen lassen und die Schaltschranktür "
                    "verriegeln. Bleibt die Meldung bestehen, den magnetischen Türkontakt "
                    "prüfen."
                ),
            ],
            "充电枪温度过高告警": [
                "Ladestecker zu heiß",
                (
                    "Den Stecker auf schwarze Brandspuren, verschlissene Kontakte und "
                    "ausreichende Kabelkühlung prüfen lassen. Das Ladekabel bei Bedarf "
                    "tauschen."
                ),
            ],
            "桩体内部过温告警": [
                "Übertemperatur im Säulengehäuse",
                ("Prüfen, ob der Lüfter läuft, und den Staubfilter von Staub und Flusen befreien."),
            ],
            "电池反接/BMS通信异常": [
                "Batterie verpolt oder BMS-Kommunikation gestört",
                (
                    "Mit den Fahrzeugdaten den Verbindungsaufbau und die Hilfsspannung "
                    "prüfen. Die Kontakte CC1/S+/S- am Stecker auf zurückgeschobene Stifte "
                    "und Oxidation untersuchen."
                ),
            ],
            "接地故障/PE线异常": [
                "Erdungsfehler oder Störung am Schutzleiter",
                (
                    "Eine Elektrofachkraft muss den PE-Anschluss in der Verteilung auf "
                    "festen Sitz prüfen und den Erdungswiderstand mit dem zulässigen "
                    "Grenzwert vergleichen."
                ),
            ],
            "交流输入过压/欠压保护": [
                "Wechselstromeingang: Über- oder Unterspannung",
                (
                    "Das Gerät zunächst geschlossen lassen. Eine Elektrofachkraft sollte "
                    "die Eingangsspannung an der Verteilung zur abendlichen Lastspitze "
                    "messen, Schwankungen prüfen und den Netzbetreiber einschalten."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "Phasenausfall am Eingang oder interner Busfehler",
                (
                    "Eine Elektrofachkraft sollte alle drei Phasen am Hauptverteiler und "
                    "den Neutralleiteranschluss auf festen Sitz prüfen."
                ),
            ],
            "充电枪电子锁故障": [
                "Verriegelung des Ladesteckers gestört",
                (
                    "Den Verriegelungsmotor auf Blockierung und den Mikroschalter auf "
                    "Schäden prüfen. Bei Bedarf die Steckereinheit ersetzen."
                ),
            ],
            "车桩通信握手失败": [
                ("Verbindungsaufbau zwischen Fahrzeug und Säule fehlgeschlagen"),
                (
                    "Die CP/CC-Kontakte auf Verschleiß und Wassereintritt prüfen und die "
                    "mechanische Rastung auf Bruch untersuchen."
                ),
            ],
            "接地/漏电保护异常": [
                "Erdungs- oder Fehlerstromschutz gestört",
                (
                    "Eine Elektrofachkraft sollte die Erdung der Verteilung am Standort und "
                    "die Isolierung des Ladekabels prüfen."
                ),
            ],
            "设备过温保护": [
                "Übertemperaturschutz aktiv",
                (
                    "Kühlluftkanäle reinigen, Lüfterlauf kontrollieren und den "
                    "Temperaturfühler im Ladestecker prüfen."
                ),
            ],
            "桩端内部控制/硬件异常": [
                "Interne Steuerungs- oder Hardwarestörung",
                (
                    "Zunächst die Firmwarestände vergleichen. Meldet nur eine Säule den "
                    "Fehler wiederholt, Hauptsteuerplatine und Leistungsmodule prüfen."
                ),
            ],
            "本地白名单/其他协议告警": [
                "Warnung zur lokalen Freigabeliste oder zum Protokoll",
                (
                    "Prüfen, ob die vom Backend übertragenen Einstellungen zur Ladefreigabe "
                    "mit dem installierten Firmwarestand vereinbar sind."
                ),
            ],
            "输出过流保护": [
                "Überstromschutz am Ausgang",
                (
                    "Den hinterlegten Nennstrom mit dem tatsächlichen Ausgangsstrom "
                    "vergleichen. Fehlkonfiguration und eine gestörte Stromregelung im "
                    "Leistungsmodul als mögliche Ursachen prüfen."
                ),
            ],
            "输入/输出电压异常": [
                ("Eingangs- oder Ausgangsspannung außerhalb des Bereichs"),
                (
                    "Eine Elektrofachkraft sollte die Versorgungsqualität am Standort "
                    "prüfen, insbesondere Spannungseinbrüche oder Überspannung bei "
                    "Spitzenlast."
                ),
            ],
            "计量电表故障": [
                "Störung des Abrechnungszählers",
                (
                    "Zählerkommunikation und Messwerte prüfen. Den Zähler bei Bedarf "
                    "instand setzen oder ersetzen."
                ),
            ],
            "功率开关/接触器故障": [
                "Leistungsschalter oder Schütz gestört",
                (
                    "Passendes Schaltgerät mitbringen. Eine Fachkraft sollte Hauptrelais "
                    "oder Schütz auf verschweißte Kontakte und sicheres Schalten prüfen."
                ),
            ],
            "物联网无线信号弱": [
                "Schwaches Mobilfunksignal",
                (
                    "Signalstärke mit anderen Säulen am Standort vergleichen. Anschluss der "
                    "4G-Antenne und Datenvolumen der SIM-Karte prüfen, bei Bedarf eine "
                    "externe Antenne montieren."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                "CP-Signal gestört oder Warnung beim AC-Erdungstest",
                (
                    "Eine Elektrofachkraft sollte zuerst den Schutzleiteranschluss am "
                    "Verteiler auf festen Sitz prüfen und dann den Ladestecker auf "
                    "Feuchtigkeit und Oxidation untersuchen."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Zeitüberschreitung beim Ladestart: Stecker sitzt nicht oder Fahrzeug antwortet nicht"),
                (
                    "Rastung und Kontaktstifte auf Verschleiß und Verschmutzung prüfen. Den "
                    "Fahrer bitten, den Stecker vollständig einzustecken."
                ),
            ],
            "充电异常中止（无电流输出）": [
                "Ladevorgang ohne Ausgangsstrom abgebrochen",
                (
                    "Zuerst ausschließen, dass das Fahrzeug keinen Strom annimmt. Bleibt "
                    "derselbe Ladepunkt wiederholt stromlos, Schützkontakte auf Abbrand "
                    "prüfen."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Verbindung zum Backend unterbrochen oder Abschaltung nach ausgebliebenem Lebenszeichen"),
                (
                    "Ausfallzeit mit dem Zeitpunkt des Abbruchs abgleichen. "
                    "Mobilfunkempfang und Anschluss der Antenne prüfen."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Ladevorgang durch Not-Halt unterbrochen",
                (
                    "Grund für den Not-Halt klären. Erst wenn die Sicherheit bestätigt ist, "
                    "den Not-Halt vor Ort entriegeln lassen."
                ),
            ],
            "绝缘异常导致订单中止": [
                "Ladevorgang wegen Isolationsfehler abgebrochen",
                (
                    "Die Isolierung des Ladekabels auf Schäden prüfen und einen "
                    "fahrzeugspezifischen Isolationsfehler ausschließen."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "Ladevorgang wegen interner Gerätestörung abgebrochen",
                (
                    "Gleichzeitige Gerätemeldungen auswerten, um zwischen Modulfehler, "
                    "Schützstörung und Überhitzung zu unterscheiden. Erst dann die "
                    "passenden Ersatzteile bereitstellen."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Fahrzeugverbindung beim Laden unerwartet getrennt",
                (
                    "Klären, ob der Stecker absichtlich gezogen wurde. Eine lose oder "
                    "gebrochene Rastung kann zum Verlust des Pilotsignals führen."
                ),
            ],
            "场站突发停电导致订单中止": [
                ("Ladevorgang durch Stromausfall am Standort abgebrochen"),
                (
                    "Prüfen, ob weitere Säulen gleichzeitig ohne Strom waren. Bei "
                    "Standortverwaltung oder Netzbetreiber klären, ob die Versorgung "
                    "wiederhergestellt ist."
                ),
            ],
            "设备异常重启导致订单中止": [
                ("Ladevorgang durch unerwarteten Geräteneustart abgebrochen"),
                (
                    "Nach ähnlichen Neustarts bei Geräten mit demselben Firmwarestand "
                    "suchen und die interne Hilfsspannung auf Stabilität prüfen."
                ),
            ],
        },
    },
    "fr": {
        "labels": {
            "现场排查": "Contrôle sur place",
            "需带备件": "Prévoir des pièces",
            "无需备件": "Aucune pièce à prévoir",
            "硬件本体故障": "Défaillance matérielle",
            "单桩网络通信异常": "Défaut réseau sur une seule borne",
            "场站级共因异常": "Cause commune à la station",
            "额定参数配置偏差": "Écart de paramétrage des valeurs nominales",
            "固件版本或协议批次异常": ("Anomalie liée à une série de micrologiciels ou de protocoles"),
            "证据不足/未知原因": "Cause inconnue ou insuffisamment étayée",
        },
        "unknown_fault": "Code défaut non répertorié",
        "unknown_stop": "Code d’arrêt non répertorié",
        "code": "code d’origine",
        "units": [
            "s",
            "min",
            "h",
            "j",
        ],
        "approx": "env.",
        "entries": {
            "急停按钮动作故障": [
                "Arrêt d’urgence déclenché",
                (
                    "Faire préciser sur place le motif de l’arrêt. Une fois la sécurité "
                    "vérifiée, déverrouiller le bouton par rotation conformément à la "
                    "notice."
                ),
            ],
            "无可用整流模块": [
                "Aucun module redresseur disponible",
                (
                    "Emporter un module de même modèle. Avant de le remplacer, faire "
                    "contrôler par un technicien qualifié l’arrivée CA, le disjoncteur "
                    "amont et la communication avec le module."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "Défaut du bouton ou du circuit d’arrêt d’urgence",
                (
                    "Faire contrôler par un technicien qualifié le bouton d’arrêt d’urgence "
                    "et le serrage des connexions du circuit de commande."
                ),
            ],
            "电表通信故障": [
                "Perte de communication avec le compteur",
                (
                    "Faire vérifier la liaison RS485 entre le compteur et la carte de "
                    "commande principale. Remplacer le compteur si nécessaire."
                ),
            ],
            "读卡器通信故障": [
                "Perte de communication avec le lecteur de cartes",
                (
                    "Vérifier si la recharge par code QR fonctionne. Si le paiement ou "
                    "l’accès par carte est nécessaire, contrôler la nappe ou remplacer la "
                    "carte du lecteur."
                ),
            ],
            "屏幕通信故障": [
                "Perte de communication avec l’écran",
                (
                    "Faire vérifier la nappe de l’écran par le service technique et "
                    "remplacer l’ensemble d’affichage si nécessaire."
                ),
            ],
            "直流接触器故障（粘连/拒动）": [
                "Contacteur CC collé ou inopérant",
                (
                    "Ne pas forcer la remise en service. Faire vérifier le contacteur CC "
                    "par un professionnel et le faire remplacer si ses contacts sont brûlés "
                    "ou soudés."
                ),
            ],
            "绝缘检测故障/告警": [
                "Défaut ou alerte de surveillance de l’isolement",
                (
                    "Vérifier si un seul véhicule ou plusieurs déclenchent l’alerte. Dans "
                    "le second cas, rechercher toute détérioration ou humidité sur le câble "
                    "et vérifier le contrôleur d’isolement."
                ),
            ],
            "急停/门禁开关打开": [
                "Circuit d’arrêt d’urgence ou contact de porte ouvert",
                (
                    "Demander à l’équipe sur place de vérifier la sécurité puis de "
                    "verrouiller la porte de l’armoire. Si l’alerte persiste, contrôler le "
                    "contact magnétique."
                ),
            ],
            "充电枪温度过高告警": [
                "Surchauffe du connecteur de charge",
                (
                    "Faire rechercher des traces de brûlure et des broches usées, puis "
                    "contrôler le refroidissement du câble. Remplacer le câble si "
                    "nécessaire."
                ),
            ],
            "桩体内部过温告警": [
                "Température excessive à l’intérieur de la borne",
                (
                    "Vérifier que le ventilateur tourne et dégager les poussières et fibres "
                    "qui obstruent le filtre."
                ),
            ],
            "电池反接/BMS通信异常": [
                ("Polarité de batterie inversée ou défaut de communication avec le BMS"),
                (
                    "À partir des journaux du véhicule, vérifier la négociation initiale et "
                    "l’alimentation auxiliaire. Contrôler les broches CC1/S+/S- du "
                    "connecteur : elles peuvent être enfoncées ou oxydées."
                ),
            ],
            "接地故障/PE线异常": [
                "Défaut de terre ou de conducteur de protection",
                (
                    "Faire contrôler par un électricien habilité le serrage du conducteur "
                    "PE au tableau et vérifier que la résistance de terre respecte le seuil "
                    "admissible."
                ),
            ],
            "交流输入过压/欠压保护": [
                ("Protection contre une surtension ou une sous-tension en entrée CA"),
                (
                    "Ne pas démonter la borne à ce stade. Faire mesurer la tension au "
                    "tableau à la pointe du soir, relever ses variations et contacter le "
                    "gestionnaire de réseau."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "Phase manquante en entrée CA ou défaut du bus interne",
                (
                    "Faire contrôler par un électricien les trois phases en entrée du "
                    "tableau général et le serrage du neutre."
                ),
            ],
            "充电枪电子锁故障": [
                "Défaut de verrouillage du connecteur",
                (
                    "Vérifier que le moteur du verrou n’est pas bloqué et que le "
                    "microrupteur est intact. Remplacer le connecteur complet si nécessaire."
                ),
            ],
            "车桩通信握手失败": [
                "Échec de la négociation entre le véhicule et la borne",
                (
                    "Vérifier l’usure des broches CP/CC, l’absence d’infiltration d’eau et "
                    "l’intégrité du loquet mécanique."
                ),
            ],
            "接地/漏电保护异常": [
                ("Défaut de mise à la terre ou de protection différentielle"),
                (
                    "Faire vérifier par un électricien la terre de la distribution "
                    "électrique et l’état de l’isolant du câble de charge."
                ),
            ],
            "设备过温保护": [
                "Protection thermique activée",
                (
                    "Dégager les conduits de refroidissement, vérifier les ventilateurs et "
                    "tester la sonde de température du connecteur."
                ),
            ],
            "桩端内部控制/硬件异常": [
                "Défaut matériel ou de commande interne de la borne",
                (
                    "Comparer d’abord les versions du micrologiciel. Si une seule borne "
                    "signale le défaut de façon répétée, contrôler sa carte principale et "
                    "ses modules de puissance."
                ),
            ],
            "本地白名单/其他协议告警": [
                "Alerte de liste d’autorisation locale ou de protocole",
                (
                    "Vérifier que les paramètres d’autorisation transmis par le système "
                    "central sont compatibles avec le micrologiciel installé."
                ),
            ],
            "输出过流保护": [
                "Protection contre les surintensités en sortie",
                (
                    "Comparer le courant nominal inscrit au registre au courant de sortie "
                    "mesuré. Rechercher une erreur de paramétrage ou un défaut de "
                    "régulation du module de puissance."
                ),
            ],
            "输入/输出电压异常": [
                "Tension anormale en entrée ou en sortie",
                (
                    "Faire contrôler la qualité de l’alimentation du site par un "
                    "électricien, notamment les creux et surtensions aux heures de pointe."
                ),
            ],
            "计量电表故障": [
                "Défaut du compteur d’énergie",
                (
                    "Contrôler la communication du compteur et la cohérence de ses mesures. "
                    "Le réparer ou le remplacer si nécessaire."
                ),
            ],
            "功率开关/接触器故障": [
                "Défaut d’interrupteur de puissance ou de contacteur",
                (
                    "Emporter l’organe de commutation adapté. Faire vérifier par un "
                    "technicien qualifié que le relais ou le contacteur principal n’est ni "
                    "collé ni bloqué."
                ),
            ],
            "物联网无线信号弱": [
                "Signal cellulaire faible",
                (
                    "Comparer la réception avec celle des autres bornes du site. Vérifier "
                    "le raccordement de l’antenne 4G et le forfait de données de la SIM ; "
                    "poser une antenne externe si nécessaire."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("Défaut du signal pilote CP ou alerte à l’autotest de terre CA"),
                (
                    "Faire vérifier en priorité par un électricien le serrage du PE au "
                    "tableau, puis rechercher humidité ou oxydation dans le connecteur."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Délai de démarrage dépassé : fiche mal insérée ou véhicule sans réponse"),
                (
                    "Contrôler le loquet et les broches : usure et saleté peuvent gêner le "
                    "contact. Demander au conducteur d’enfoncer complètement la fiche."
                ),
            ],
            "充电异常中止（无电流输出）": [
                "Recharge interrompue sans courant en sortie",
                (
                    "Écarter d’abord un refus de charge du véhicule. Si le même connecteur "
                    "ne délivre régulièrement aucun courant, vérifier les contacts du "
                    "contacteur à la recherche de brûlures."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Liaison centrale interrompue ou arrêt sur absence de signal de vie"),
                (
                    "Comparer la période de déconnexion avec l’heure de l’arrêt. Vérifier "
                    "la réception du modem cellulaire et le raccordement de l’antenne."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Session interrompue par un arrêt d’urgence",
                (
                    "Établir le motif de l’arrêt. Faire réarmer le bouton sur place "
                    "uniquement après confirmation de la sécurité."
                ),
            ],
            "绝缘异常导致订单中止": [
                "Session interrompue par un défaut d’isolement",
                (
                    "Vérifier l’isolant du câble de charge et écarter un défaut d’isolement "
                    "propre à un véhicule."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                ("Session interrompue par une défaillance interne de la borne"),
                (
                    "Consulter les alarmes émises à la même heure pour déterminer si le "
                    "module, le contacteur ou une surchauffe est en cause avant de préparer "
                    "les pièces."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Déconnexion imprévue du véhicule pendant la charge",
                (
                    "Vérifier si la fiche a été retirée volontairement. Un loquet desserré "
                    "ou cassé peut avoir interrompu le signal pilote."
                ),
            ],
            "场站突发停电导致订单中止": [
                "Session interrompue par une coupure du site",
                (
                    "Vérifier si les bornes voisines ont perdu l’alimentation au même "
                    "moment. Confirmer son rétablissement auprès du gestionnaire du site ou "
                    "du réseau."
                ),
            ],
            "设备异常重启导致订单中止": [
                "Session interrompue par un redémarrage imprévu",
                (
                    "Rechercher des redémarrages similaires sur les bornes du même lot de "
                    "micrologiciels et contrôler la stabilité de l’alimentation auxiliaire "
                    "interne."
                ),
            ],
        },
    },
    "es": {
        "labels": {
            "现场排查": "Revisar en la estación",
            "需带备件": "Llevar repuestos",
            "无需备件": "Sin repuestos previstos",
            "硬件本体故障": "Fallo de componentes del equipo",
            "单桩网络通信异常": "Fallo de red de un solo cargador",
            "场站级共因异常": "Causa común en la estación",
            "额定参数配置偏差": "Desajuste de parámetros nominales",
            "固件版本或协议批次异常": "Incidencia de un lote de firmware o protocolo",
            "证据不足/未知原因": "Causa desconocida o sin pruebas suficientes",
        },
        "unknown_fault": "Código de fallo no catalogado",
        "unknown_stop": "Código de parada no catalogado",
        "code": "código original",
        "units": [
            "s",
            "min",
            "h",
            "d",
        ],
        "approx": "aprox.",
        "entries": {
            "急停按钮动作故障": [
                "Parada de emergencia activada",
                (
                    "Pida al personal de la estación que averigüe el motivo de la parada. "
                    "Una vez confirmada la seguridad, desbloquee el pulsador girándolo "
                    "según el manual."
                ),
            ],
            "无可用整流模块": [
                "No hay módulos rectificadores disponibles",
                (
                    "Lleve un módulo del mismo modelo. Antes del cambio, un técnico "
                    "cualificado debe revisar la entrada de CA, el interruptor automático "
                    "aguas arriba y la comunicación del módulo."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                ("Fallo del pulsador o del circuito de parada de emergencia"),
                (
                    "Pida a un técnico cualificado que compruebe el pulsador de emergencia "
                    "y si hay conexiones flojas en el circuito de mando."
                ),
            ],
            "电表通信故障": [
                "Pérdida de comunicación con el contador",
                (
                    "Revise con mantenimiento el cableado RS485 entre el contador y la "
                    "placa principal. Sustituya el contador si es necesario."
                ),
            ],
            "读卡器通信故障": [
                "Pérdida de comunicación con el lector de tarjetas",
                (
                    "Compruebe si se puede iniciar una carga por código QR. Si hace falta "
                    "la tarjeta, revise el cable plano o sustituya la placa del lector."
                ),
            ],
            "屏幕通信故障": [
                "Pérdida de comunicación con la pantalla",
                (
                    "Pida a mantenimiento que compruebe el cable plano y, si procede, "
                    "cambie el conjunto de la pantalla."
                ),
            ],
            "直流接触器故障（粘连/拒动）": [
                "Contactor de CC pegado o sin respuesta",
                (
                    "No fuerce la puesta en servicio. Un técnico cualificado debe revisar "
                    "el contactor de CC y sustituirlo si tiene contactos quemados o "
                    "soldados."
                ),
            ],
            "绝缘检测故障/告警": [
                "Fallo o aviso de vigilancia del aislamiento",
                (
                    "Compruebe si el aviso aparece con uno o con varios vehículos. Si "
                    "afecta a varios, revise el cable de carga por daños o humedad y "
                    "compruebe el monitor de aislamiento."
                ),
            ],
            "急停/门禁开关打开": [
                "Circuito de emergencia o contacto de puerta abierto",
                (
                    "Pida al personal que confirme la seguridad y cierre bien la puerta del "
                    "armario. Si persiste el aviso, revise el contacto magnético."
                ),
            ],
            "充电枪温度过高告警": [
                "Sobretemperatura del conector de carga",
                (
                    "Pida a mantenimiento que busque contactos ennegrecidos y pines "
                    "desgastados y que revise la refrigeración del cable. Cambie el cable "
                    "si es necesario."
                ),
            ],
            "桩体内部过温告警": [
                "Temperatura elevada en el interior del cargador",
                ("Compruebe que gira el ventilador y retire polvo y fibras que obstruyan el filtro."),
            ],
            "电池反接/BMS通信异常": [
                ("Polaridad de batería invertida o fallo de comunicación con el BMS"),
                (
                    "Consulte los registros del vehículo para comprobar la negociación "
                    "inicial y la alimentación auxiliar. Revise si los pines CC1/S+/S- del "
                    "conector están hundidos u oxidados."
                ),
            ],
            "接地故障/PE线异常": [
                "Fallo de tierra o del conductor de protección",
                (
                    "Un electricista habilitado debe comprobar la conexión PE del cuadro y "
                    "medir si la resistencia de tierra supera el límite admisible."
                ),
            ],
            "交流输入过压/欠压保护": [
                ("Protección por sobretensión o subtensión en la entrada de CA"),
                (
                    "No desmonte el equipo todavía. Pida a un electricista que mida la "
                    "tensión de entrada en el cuadro durante la punta de la tarde, "
                    "compruebe sus fluctuaciones y avise a la distribuidora."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "Falta de fase en CA o fallo del bus interno",
                (
                    "Pida a un electricista que compruebe las tres fases de entrada del "
                    "cuadro principal y el apriete del neutro."
                ),
            ],
            "充电枪电子锁故障": [
                "Fallo del bloqueo del conector",
                (
                    "Compruebe si el motor del cierre está atascado o el microinterruptor "
                    "dañado. Sustituya el conector completo si procede."
                ),
            ],
            "车桩通信握手失败": [
                "Falló la negociación entre vehículo y cargador",
                (
                    "Revise los pines CP/CC por desgaste o entrada de agua y compruebe que "
                    "el pestillo mecánico no esté roto."
                ),
            ],
            "接地/漏电保护异常": [
                "Fallo de tierra o de protección diferencial",
                (
                    "Un electricista debe revisar la puesta a tierra de la distribución de "
                    "la estación y el aislamiento del cable de carga."
                ),
            ],
            "设备过温保护": [
                "Protección térmica activada",
                (
                    "Despeje los conductos de refrigeración, compruebe los ventiladores y "
                    "revise la sonda de temperatura del conector."
                ),
            ],
            "桩端内部控制/硬件异常": [
                "Fallo interno de control o de hardware",
                (
                    "Compare primero las versiones de firmware. Si el fallo persiste en un "
                    "solo cargador, revise su placa principal y los módulos de potencia."
                ),
            ],
            "本地白名单/其他协议告警": [
                ("Aviso de lista local de autorizaciones u otro aviso de protocolo"),
                (
                    "Compruebe la compatibilidad entre los ajustes de autorización enviados "
                    "por el sistema central y el firmware instalado."
                ),
            ],
            "输出过流保护": [
                "Protección por sobrecorriente en la salida",
                (
                    "Compare la corriente nominal del inventario con la salida medida. "
                    "Busque un error de configuración o un módulo de potencia que no regule "
                    "la corriente."
                ),
            ],
            "输入/输出电压异常": [
                "Tensión anormal en la entrada o en la salida",
                (
                    "Pida a un electricista que compruebe la calidad del suministro, "
                    "especialmente caídas de tensión o sobretensiones en horas punta."
                ),
            ],
            "计量电表故障": [
                "Fallo del contador de energía",
                (
                    "Compruebe la comunicación y las lecturas del contador. Repárelo o "
                    "sustitúyalo si es necesario."
                ),
            ],
            "功率开关/接触器故障": [
                "Fallo del interruptor de potencia o del contactor",
                (
                    "Lleve el elemento de maniobra adecuado. Un técnico cualificado debe "
                    "comprobar si el relé principal o el contactor tiene contactos pegados "
                    "o no conmuta."
                ),
            ],
            "物联网无线信号弱": [
                "Señal móvil débil",
                (
                    "Compare la señal con la de otros equipos de la estación. Compruebe la "
                    "conexión de la antena 4G y los datos disponibles de la SIM. Instale "
                    "una antena externa si hace falta."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("Fallo del piloto CP o aviso de autocomprobación de tierra en CA"),
                (
                    "Un electricista debe revisar primero la conexión PE del cuadro. "
                    "Después, compruebe si hay humedad u óxido en el conector."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Tiempo de arranque agotado: conector mal insertado o vehículo sin respuesta"),
                (
                    "Revise el pestillo y los pines por desgaste o suciedad. Indique al "
                    "conductor que introduzca el conector hasta el fondo."
                ),
            ],
            "充电异常中止（无电流输出）": [
                "Carga interrumpida sin corriente de salida",
                (
                    "Descarte primero que el vehículo rechace la carga. Si el mismo "
                    "conector falla repetidamente, revise si los contactos del contactor "
                    "están quemados."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Enlace con el sistema central perdido o parada por falta de señal de actividad"),
                (
                    "Compare el intervalo sin conexión con la hora de la parada. Revise la "
                    "señal móvil y la conexión de la antena."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Sesión interrumpida por una parada de emergencia",
                (
                    "Averigüe por qué se pulsó la parada. Pida al personal que rearme el "
                    "pulsador únicamente cuando sea seguro."
                ),
            ],
            "绝缘异常导致订单中止": [
                "Sesión interrumpida por un fallo de aislamiento",
                (
                    "Inspeccione el aislamiento del cable de carga y descarte que el "
                    "defecto corresponda a un vehículo concreto."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "Sesión interrumpida por un fallo interno del cargador",
                (
                    "Consulte las alarmas simultáneas para distinguir entre un fallo de "
                    "módulo, un contactor defectuoso o sobretemperatura antes de preparar "
                    "los repuestos."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Desconexión imprevista del vehículo durante la carga",
                (
                    "Confirme si se retiró el conector voluntariamente. Compruebe si un "
                    "pestillo flojo o roto pudo interrumpir la señal piloto."
                ),
            ],
            "场站突发停电导致订单中止": [
                ("Sesión interrumpida por un corte de suministro en la estación"),
                (
                    "Compruebe si otras unidades perdieron tensión a la vez. Confirme la "
                    "reposición del suministro con el responsable del recinto o la "
                    "distribuidora."
                ),
            ],
            "设备异常重启导致订单中止": [
                ("Sesión interrumpida por un reinicio imprevisto del cargador"),
                (
                    "Busque reinicios similares en equipos del mismo lote de firmware y "
                    "compruebe la estabilidad de la alimentación auxiliar interna."
                ),
            ],
        },
    },
    "pt": {
        "labels": {
            "现场排查": "Verificar no local",
            "需带备件": "Levar peças de reposição",
            "无需备件": "Dispensa peças de reposição",
            "硬件本体故障": "Falha física do equipamento",
            "单桩网络通信异常": "Falha de rede num único carregador",
            "场站级共因异常": "Causa comum à estação",
            "额定参数配置偏差": "Divergência nos parâmetros nominais",
            "固件版本或协议批次异常": ("Anomalia associada ao lote de firmware ou ao protocolo"),
            "证据不足/未知原因": "Causa desconhecida ou evidência insuficiente",
        },
        "unknown_fault": "Código de falha não catalogado",
        "unknown_stop": "Código de paragem não catalogado",
        "code": "código original",
        "units": [
            "s",
            "min",
            "h",
            "d",
        ],
        "approx": "aprox.",
        "entries": {
            "急停按钮动作故障": [
                "Paragem de emergência acionada",
                (
                    "Peça à equipa local que confirme o motivo da paragem. Depois de "
                    "garantir a segurança, rode o botão para o desbloquear conforme o "
                    "manual."
                ),
            ],
            "无可用整流模块": [
                "Nenhum módulo retificador disponível",
                (
                    "Leve um módulo do mesmo modelo. Antes de o substituir, um técnico "
                    "qualificado deve verificar a entrada CA, o disjuntor a montante e a "
                    "comunicação do módulo."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "Falha no botão ou no circuito de emergência",
                (
                    "Peça a um técnico qualificado que verifique o botão de emergência e "
                    "procure ligações soltas no circuito de comando."
                ),
            ],
            "电表通信故障": [
                "Falha de comunicação com o contador",
                (
                    "A manutenção deve verificar a cablagem RS485 entre o contador e a "
                    "placa de controlo principal e substituir o contador se necessário."
                ),
            ],
            "读卡器通信故障": [
                "Falha de comunicação com o leitor de cartões",
                (
                    "Confirme se o carregamento por código QR funciona. Se for preciso usar "
                    "cartão, verifique o cabo flexível ou substitua a placa do leitor."
                ),
            ],
            "屏幕通信故障": [
                "Falha de comunicação com o ecrã",
                (
                    "Peça à manutenção que verifique o cabo flexível do ecrã e substitua o "
                    "conjunto se necessário."
                ),
            ],
            "直流接触器故障（粘连/拒动）": [
                "Contactor de CC colado ou sem atuação",
                (
                    "Não force o regresso ao serviço. Um técnico qualificado deve verificar "
                    "o contactor de CC e substituí-lo se os contactos estiverem queimados "
                    "ou soldados."
                ),
            ],
            "绝缘检测故障/告警": [
                "Falha ou aviso da monitorização do isolamento",
                (
                    "Verifique se o aviso é emitido com um ou com vários veículos. No "
                    "segundo caso, procure danos ou humidade no cabo e verifique o monitor "
                    "de isolamento."
                ),
            ],
            "急停/门禁开关打开": [
                "Circuito de emergência ou contacto da porta aberto",
                (
                    "Peça à equipa local que confirme a segurança e feche bem a porta do "
                    "armário. Se o aviso persistir, verifique o contacto magnético."
                ),
            ],
            "充电枪温度过高告警": [
                "Temperatura excessiva no conector de carga",
                (
                    "A manutenção deve procurar contactos enegrecidos e pinos gastos e "
                    "verificar a refrigeração do cabo. Substitua o cabo se necessário."
                ),
            ],
            "桩体内部过温告警": [
                "Temperatura excessiva no interior do carregador",
                ("Verifique se o ventilador gira e retire o pó e as fibras que obstruem o filtro."),
            ],
            "电池反接/BMS通信异常": [
                ("Polaridade da bateria invertida ou falha de comunicação com o BMS"),
                (
                    "Consulte os registos do veículo para verificar a negociação inicial e "
                    "a alimentação auxiliar. Procure pinos CC1/S+/S- recuados ou oxidados "
                    "no conector."
                ),
            ],
            "接地故障/PE线异常": [
                "Falha de terra ou do condutor de proteção",
                (
                    "Um eletricista habilitado deve verificar o aperto do condutor PE no "
                    "quadro e confirmar que a resistência de terra não ultrapassa o limite."
                ),
            ],
            "交流输入过压/欠压保护": [
                ("Proteção contra sobretensão ou subtensão na entrada CA"),
                (
                    "Não desmonte o equipamento nesta fase. Peça a um eletricista que meça "
                    "a tensão no quadro durante o pico da tarde, verifique as oscilações e "
                    "contacte o operador da rede."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                ("Falta de fase na entrada CA ou falha do barramento interno"),
                (
                    "Um eletricista deve verificar as três fases de entrada no quadro geral "
                    "e o aperto da ligação do neutro."
                ),
            ],
            "充电枪电子锁故障": [
                "Falha no bloqueio do conector de carga",
                (
                    "Verifique se o motor de bloqueio está preso ou se o microinterruptor "
                    "está danificado. Substitua o conjunto do conector se necessário."
                ),
            ],
            "车桩通信握手失败": [
                "Falha na negociação entre veículo e carregador",
                (
                    "Procure desgaste ou infiltração de água nos pinos CP/CC e verifique se "
                    "o fecho mecânico está partido."
                ),
            ],
            "接地/漏电保护异常": [
                "Falha de ligação à terra ou de proteção diferencial",
                (
                    "Um eletricista deve verificar a ligação à terra da distribuição "
                    "elétrica e o estado do isolamento do cabo de carga."
                ),
            ],
            "设备过温保护": [
                "Proteção térmica ativada",
                (
                    "Desobstrua os canais de refrigeração, verifique os ventiladores e "
                    "teste a sonda de temperatura do conector."
                ),
            ],
            "桩端内部控制/硬件异常": [
                "Falha interna de comando ou de hardware",
                (
                    "Compare primeiro as versões de firmware. Se apenas um carregador "
                    "continuar a apresentar a falha, verifique a placa principal e os "
                    "módulos de potência."
                ),
            ],
            "本地白名单/其他协议告警": [
                "Aviso da lista local de autorizações ou do protocolo",
                (
                    "Verifique a compatibilidade das definições de autorização enviadas "
                    "pelo sistema central com a versão de firmware instalada."
                ),
            ],
            "输出过流保护": [
                "Proteção contra sobrecorrente na saída",
                (
                    "Compare a corrente nominal registada com a corrente efetiva de saída. "
                    "Verifique se há um erro de configuração ou falha de regulação no "
                    "módulo de potência."
                ),
            ],
            "输入/输出电压异常": [
                "Tensão anómala na entrada ou saída",
                (
                    "Peça a um eletricista que avalie a qualidade da alimentação, com "
                    "atenção a quedas de tensão e sobretensões nas horas de ponta."
                ),
            ],
            "计量电表故障": [
                "Falha no contador de energia",
                ("Verifique a comunicação e as leituras do contador. Repare-o ou substitua-o se necessário."),
            ],
            "功率开关/接触器故障": [
                "Falha no interruptor de potência ou no contactor",
                (
                    "Leve o componente de manobra adequado. Um técnico qualificado deve "
                    "verificar se o relé ou o contactor principal tem contactos colados ou "
                    "não atua."
                ),
            ],
            "物联网无线信号弱": [
                "Sinal móvel fraco",
                (
                    "Compare o sinal com o dos outros carregadores da estação. Verifique a "
                    "ligação da antena 4G e o saldo de dados do SIM. Instale uma antena "
                    "externa se necessário."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("Falha no piloto CP ou aviso do autoteste de terra em CA"),
                (
                    "Um eletricista deve verificar primeiro o aperto do condutor PE no "
                    "quadro e depois procurar humidade ou oxidação no conector."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Tempo de arranque esgotado: ficha mal encaixada ou veículo sem resposta"),
                (
                    "Inspecione o fecho e os pinos quanto a desgaste ou sujidade. Peça ao "
                    "condutor que encaixe a ficha até ao fim."
                ),
            ],
            "充电异常中止（无电流输出）": [
                "Carga interrompida sem corrente de saída",
                (
                    "Comece por excluir uma recusa de carga pelo veículo. Se o problema se "
                    "repetir no mesmo conector, verifique se os contactos do contactor "
                    "estão queimados."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Ligação ao sistema central perdida ou paragem por ausência de sinal de atividade"),
                (
                    "Compare o período sem ligação com a hora da paragem. Verifique o sinal "
                    "móvel e a ligação da antena."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Sessão interrompida por paragem de emergência",
                (
                    "Determine o motivo da paragem. Peça à equipa local que rearme o botão "
                    "apenas depois de confirmada a segurança."
                ),
            ],
            "绝缘异常导致订单中止": [
                "Sessão interrompida por falha de isolamento",
                (
                    "Verifique se o isolamento do cabo está danificado e exclua uma falha "
                    "específica do veículo."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "Sessão interrompida por falha interna do carregador",
                (
                    "Cruze os alarmes emitidos à mesma hora para distinguir entre falha de "
                    "módulo, problema no contactor ou sobreaquecimento antes de preparar as "
                    "peças."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Veículo desligado inesperadamente durante a carga",
                (
                    "Confirme se a ficha foi retirada de propósito. Verifique se uma folga "
                    "ou rutura no fecho provocou a perda do sinal piloto."
                ),
            ],
            "场站突发停电导致订单中止": [
                "Sessão interrompida por corte de energia na estação",
                (
                    "Verifique se outros carregadores ficaram sem energia ao mesmo tempo. "
                    "Confirme a reposição do fornecimento com a gestão do espaço ou o "
                    "operador de rede."
                ),
            ],
            "设备异常重启导致订单中止": [
                ("Sessão interrompida por reinício inesperado do carregador"),
                (
                    "Procure reinícios semelhantes em unidades do mesmo lote de firmware e "
                    "verifique a estabilidade da alimentação auxiliar interna."
                ),
            ],
        },
    },
    "vi": {
        "labels": {
            "现场排查": "Kiểm tra tại trạm",
            "需带备件": "Mang phụ tùng thay thế",
            "无需备件": "Không cần phụ tùng",
            "硬件本体故障": "Lỗi phần cứng của thiết bị",
            "单桩网络通信异常": "Lỗi mạng tại một trụ sạc",
            "场站级共因异常": "Sự cố có nguyên nhân chung tại trạm",
            "额定参数配置偏差": "Sai lệch thông số định mức",
            "固件版本或协议批次异常": "Bất thường theo lô phần sụn hoặc giao thức",
            "证据不足/未知原因": "Chưa đủ bằng chứng để xác định nguyên nhân",
        },
        "unknown_fault": "Mã lỗi chưa có trong danh mục",
        "unknown_stop": "Mã dừng chưa có trong danh mục",
        "code": "mã gốc",
        "units": [
            "giây",
            "phút",
            "giờ",
            "ngày",
        ],
        "approx": "khoảng",
        "entries": {
            "急停按钮动作故障": [
                "Nút dừng khẩn cấp đã được nhấn",
                (
                    "Yêu cầu nhân viên tại trạm xác minh lý do dừng. Chỉ khi đã bảo đảm an "
                    "toàn mới xoay nhả nút theo hướng dẫn của thiết bị."
                ),
            ],
            "无可用整流模块": [
                "Không có mô-đun chỉnh lưu sẵn sàng",
                (
                    "Mang theo mô-đun chỉnh lưu cùng loại. Trước khi thay, giao kỹ thuật "
                    "viên có chuyên môn kiểm tra nguồn AC đầu vào, thiết bị đóng cắt phía "
                    "trước và đường truyền của mô-đun."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "Lỗi nút hoặc mạch dừng khẩn cấp",
                (
                    "Nhờ kỹ thuật viên kiểm tra công tắc dừng khẩn cấp và tìm các mối nối "
                    "lỏng trong mạch điều khiển."
                ),
            ],
            "电表通信故障": [
                "Mất liên lạc với công tơ",
                (
                    "Nhờ đội bảo trì kiểm tra dây RS485 giữa công tơ và bo điều khiển "
                    "chính. Thay công tơ nếu cần."
                ),
            ],
            "读卡器通信故障": [
                "Mất liên lạc với đầu đọc thẻ",
                (
                    "Kiểm tra xem có thể bắt đầu sạc bằng mã QR hay không. Nếu cần dùng "
                    "thẻ, kiểm tra cáp dẹt hoặc thay bo đọc thẻ."
                ),
            ],
            "屏幕通信故障": [
                "Mất liên lạc với màn hình",
                ("Nhờ đội bảo trì kiểm tra cáp dẹt của màn hình; thay cụm màn hình nếu cần."),
            ],
            "直流接触器故障（粘连/拒动）": [
                "Công tắc tơ DC dính tiếp điểm hoặc không tác động",
                (
                    "Không ép thiết bị hoạt động trở lại. Giao kỹ thuật viên có chuyên môn "
                    "kiểm tra và thay công tắc tơ DC nếu tiếp điểm bị cháy hoặc dính."
                ),
            ],
            "绝缘检测故障/告警": [
                "Cảnh báo hoặc lỗi giám sát cách điện",
                (
                    "Xác định cảnh báo chỉ xuất hiện với một xe hay nhiều xe. Nếu nhiều xe "
                    "đều gặp, kiểm tra cáp sạc có hỏng hoặc ẩm không và kiểm tra bộ giám "
                    "sát cách điện."
                ),
            ],
            "急停/门禁开关打开": [
                "Mạch dừng khẩn cấp hoặc tiếp điểm cửa đang hở",
                (
                    "Yêu cầu nhân viên tại trạm xác nhận an toàn và khóa chặt cửa tủ. Nếu "
                    "còn cảnh báo, kiểm tra công tắc từ của cửa."
                ),
            ],
            "充电枪温度过高告警": [
                "Đầu nối sạc quá nóng",
                (
                    "Nhờ đội bảo trì tìm vết cháy đen, kiểm tra độ mòn của chân cắm và khả "
                    "năng làm mát cáp. Thay cáp sạc nếu cần."
                ),
            ],
            "桩体内部过温告警": [
                "Nhiệt độ trong trụ sạc quá cao",
                ("Kiểm tra quạt làm mát có ngừng quay không và làm sạch bụi, xơ sợi bám kín lưới lọc."),
            ],
            "电池反接/BMS通信异常": [
                "Đấu ngược cực pin hoặc lỗi liên lạc với BMS",
                (
                    "Đối chiếu nhật ký xe để kiểm tra quá trình bắt tay với trụ và nguồn "
                    "phụ. Kiểm tra các chân CC1/S+/S- có bị tụt hoặc oxy hóa không."
                ),
            ],
            "接地故障/PE线异常": [
                "Lỗi nối đất hoặc dây bảo vệ PE",
                (
                    "Nhờ thợ điện đủ điều kiện kiểm tra đầu nối PE tại tủ phân phối và đo "
                    "xem điện trở nối đất có vượt giới hạn cho phép không."
                ),
            ],
            "交流输入过压/欠压保护": [
                "Bảo vệ quá áp hoặc thấp áp đầu vào AC",
                (
                    "Chưa tháo thiết bị. Nhờ thợ điện đo điện áp đầu vào tại tủ lúc cao "
                    "điểm buổi tối, kiểm tra dao động và liên hệ đơn vị điện lực."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "Mất pha đầu vào AC hoặc lỗi bus nội bộ",
                ("Nhờ thợ điện kiểm tra đủ ba pha tại tủ điện tổng của trạm và độ chắc của dây trung tính."),
            ],
            "充电枪电子锁故障": [
                "Lỗi khóa điện của đầu nối sạc",
                (
                    "Kiểm tra mô-tơ khóa có bị kẹt hoặc công tắc hành trình có hỏng không. "
                    "Thay cụm đầu nối nếu cần."
                ),
            ],
            "车桩通信握手失败": [
                "Xe và trụ sạc không bắt tay được",
                ("Kiểm tra chân tín hiệu CP/CC có mòn hoặc bị nước vào không và lẫy cơ khí có bị gãy không."),
            ],
            "接地/漏电保护异常": [
                "Lỗi nối đất hoặc bảo vệ dòng rò",
                (
                    "Nhờ thợ điện kiểm tra nối đất của hệ thống phân phối tại trạm và tình "
                    "trạng vỏ cách điện của cáp sạc."
                ),
            ],
            "设备过温保护": [
                "Bảo vệ quá nhiệt đã tác động",
                ("Làm sạch đường thông gió, kiểm tra quạt hoạt động và thử cảm biến nhiệt ở đầu nối sạc."),
            ],
            "桩端内部控制/硬件异常": [
                "Lỗi điều khiển hoặc phần cứng bên trong trụ",
                (
                    "So sánh phiên bản phần sụn trước. Nếu chỉ một trụ liên tục báo lỗi, "
                    "kiểm tra bo điều khiển chính và các mô-đun công suất."
                ),
            ],
            "本地白名单/其他协议告警": [
                ("Cảnh báo danh sách cho phép cục bộ hoặc cảnh báo giao thức khác"),
                (
                    "Kiểm tra cấu hình xác thực do hệ thống trung tâm gửi xuống có tương "
                    "thích với phần sụn hiện tại không."
                ),
            ],
            "输出过流保护": [
                "Bảo vệ quá dòng đầu ra",
                (
                    "So sánh dòng định mức trong sổ thiết bị với dòng đầu ra thực đo. Kiểm "
                    "tra sai lệch cấu hình và khả năng mô-đun công suất không điều chỉnh "
                    "được dòng."
                ),
            ],
            "输入/输出电压异常": [
                "Điện áp đầu vào hoặc đầu ra bất thường",
                (
                    "Nhờ thợ điện kiểm tra chất lượng nguồn của trạm, đặc biệt các đợt sụt "
                    "áp hoặc quá áp vào giờ cao điểm."
                ),
            ],
            "计量电表故障": [
                "Lỗi công tơ đo điện năng",
                ("Kiểm tra cả đường truyền và số đo của công tơ. Sửa hoặc thay công tơ nếu cần."),
            ],
            "功率开关/接触器故障": [
                "Lỗi công tắc công suất hoặc công tắc tơ",
                (
                    "Mang theo thiết bị đóng cắt phù hợp. Giao kỹ thuật viên kiểm tra rơ-le "
                    "hoặc công tắc tơ mạch chính có dính tiếp điểm hay không tác động không."
                ),
            ],
            "物联网无线信号弱": [
                "Tín hiệu di động yếu",
                (
                    "So sánh tín hiệu với các trụ khác trong trạm. Kiểm tra kết nối ăng-ten "
                    "4G và dung lượng dữ liệu của SIM; lắp ăng-ten ngoài nếu cần."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("Lỗi tín hiệu điều khiển CP hoặc cảnh báo tự kiểm tra nối đất AC"),
                (
                    "Nhờ thợ điện kiểm tra trước xem đầu nối PE tại tủ phân phối có lỏng "
                    "không, sau đó kiểm tra đầu nối sạc có ẩm hoặc oxy hóa không."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Hết thời gian bắt tay khi khởi động: cắm chưa hết hoặc xe không phản hồi"),
                (
                    "Kiểm tra lẫy khóa và chân cắm có mòn hay bẩn không. Nhắc người lái cắm "
                    "đầu nối hết hành trình."
                ),
            ],
            "充电异常中止（无电流输出）": [
                "Sạc dừng bất thường vì không có dòng ra",
                (
                    "Trước tiên loại trừ khả năng xe từ chối nhận điện. Nếu cùng một đầu "
                    "nối nhiều lần không có dòng, kiểm tra tiếp điểm công tắc tơ có bị cháy "
                    "không."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Mất kết nối trung tâm hoặc nền tảng dừng sạc do mất tín hiệu định kỳ"),
                (
                    "Đối chiếu khoảng mất kết nối với thời điểm ngừng sạc. Kiểm tra tín "
                    "hiệu SIM và kết nối ăng-ten."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Phiên sạc bị ngắt do nhấn nút dừng khẩn cấp",
                ("Xác minh lý do dừng. Chỉ yêu cầu nhân viên tại trạm nhả nút sau khi đã xác nhận an toàn."),
            ],
            "绝缘异常导致订单中止": [
                "Phiên sạc bị ngắt do lỗi cách điện",
                (
                    "Kiểm tra cáp sạc có hỏng lớp cách điện không, đồng thời loại trừ lỗi "
                    "cách điện chỉ xảy ra trên một xe cụ thể."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "Phiên sạc bị ngắt do lỗi bên trong trụ",
                (
                    "Đối chiếu các cảnh báo cùng thời điểm để xác định lỗi mô-đun, công tắc "
                    "tơ hay quá nhiệt trước khi chuẩn bị phụ tùng."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Xe mất kết nối đột ngột trong lúc sạc",
                (
                    "Xác nhận có người chủ động rút đầu nối hay không. Kiểm tra lẫy khóa bị "
                    "lỏng hoặc gãy có làm mất tín hiệu điều khiển không."
                ),
            ],
            "场站突发停电导致订单中止": [
                "Phiên sạc bị ngắt do trạm mất điện đột ngột",
                (
                    "Kiểm tra các trụ khác có mất điện cùng lúc không. Liên hệ đơn vị quản "
                    "lý mặt bằng hoặc điện lực để xác nhận việc cấp điện trở lại."
                ),
            ],
            "设备异常重启导致订单中止": [
                "Phiên sạc bị ngắt do trụ khởi động lại bất thường",
                (
                    "Kiểm tra các trụ cùng lô phần sụn có khởi động lại tương tự không và "
                    "kiểm tra độ ổn định của nguồn phụ bên trong."
                ),
            ],
        },
    },
    "mn": {
        "labels": {
            "现场排查": "Газар дээр нь шалгах",
            "需带备件": "Сэлбэг авч очих",
            "无需备件": "Сэлбэг шаардлагагүй",
            "硬件本体故障": "Тоног төхөөрөмжийн эд ангийн гэмтэл",
            "单桩网络通信异常": "Нэг цэнэглэгчийн сүлжээний доголдол",
            "场站级共因异常": "Станцын хэмжээнд нөлөөлсөн нийтлэг шалтгаан",
            "额定参数配置偏差": "Нэрлэсэн үзүүлэлтийн тохиргооны зөрүү",
            "固件版本或协议批次异常": ("Программ хангамжийн хувилбар эсвэл протоколын цувралын доголдол"),
            "证据不足/未知原因": "Шалтгааныг тогтооход баримт хангалтгүй",
        },
        "unknown_fault": "Бүртгэлгүй гэмтлийн код",
        "unknown_stop": "Бүртгэлгүй зогсолтын код",
        "code": "эх кодын утга",
        "units": [
            "сек",
            "мин",
            "цаг",
            "хоног",
        ],
        "approx": "ойролцоогоор",
        "entries": {
            "急停按钮动作故障": [
                "Ослын зогсоох товч дарагдсан",
                (
                    "Товчийг яагаад дарсныг станцын ажилтнаас тодруулна. Аюулгүй болсныг "
                    "баталгаажуулсны дараа л зааврын дагуу товчийг эргүүлж суллана."
                ),
            ],
            "无可用整流模块": [
                "Ашиглах боломжтой шулуутгагч модуль алга",
                (
                    "Ижил загварын модуль авч очно. Солихоос өмнө мэргэжлийн техникчээр "
                    "хувьсах гүйдлийн оролт, оролтын автомат таслуур болон модулийн холбоог "
                    "шалгуулна."
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "Ослын зогсоох товч эсвэл түүний хэлхээ гэмтсэн",
                (
                    "Ослын унтраалга болон удирдлагын хэлхээний утасны холболт суларсан "
                    "эсэхийг мэргэжлийн техникчээр шалгуулна."
                ),
            ],
            "电表通信故障": [
                "Тоолууртай холбоо тасарсан",
                (
                    "Тоолуур ба үндсэн удирдлагын хавтанг холбосон RS485 утсыг засварын "
                    "ажилтнаар шалгуулна. Шаардлагатай бол тоолуурыг солино."
                ),
            ],
            "读卡器通信故障": [
                "Карт уншигчтай холбоо тасарсан",
                (
                    "QR кодоор цэнэглэж болох эсэхийг шалгана. Карт ашиглах шаардлагатай "
                    "бол туузан кабелийг шалгаж, гэмтсэн бол уншигчийн хавтанг солино."
                ),
            ],
            "屏幕通信故障": [
                "Дэлгэцтэй холбоо тасарсан",
                (
                    "Дэлгэцийн туузан кабелийг засварын ажилтнаар шалгуулж, шаардлагатай "
                    "бол дэлгэцийн угсрааг солино."
                ),
            ],
            "直流接触器故障（粘连/拒动）": [
                ("Тогтмол гүйдлийн контактор наалдсан эсвэл ажиллахгүй байна"),
                (
                    "Гэмтэлтэй төхөөрөмжийг хүчээр ажиллуулж болохгүй. Контактыг мэргэжлийн "
                    "хүнээр шалгуулж, түлэгдсэн эсвэл гагнагдаж наалдсан бол контакторыг "
                    "солино."
                ),
            ],
            "绝缘检测故障/告警": [
                "Тусгаарлалтын хяналтын гэмтэл эсвэл анхааруулга",
                (
                    "Дохио нэг машинд уу, хэд хэдэн машинд уу гэдгийг тогтооно. Олон машинд "
                    "илэрвэл цэнэглэх кабель гэмтсэн, чийг авсан эсэх болон тусгаарлалтын "
                    "хяналтын модулийг шалгана."
                ),
            ],
            "急停/门禁开关打开": [
                ("Ослын унтраалгын хэлхээ эсвэл хаалганы контакт нээлттэй"),
                (
                    "Аюулгүй байдлыг газар дээр нь шалгуулж, шүүгээний хаалгыг түгжүүлнэ. "
                    "Дохио арилахгүй бол хаалганы соронзон унтраалгыг шалгана."
                ),
            ],
            "充电枪温度过高告警": [
                "Цэнэглэх залгуур хэт халсан",
                (
                    "Залгуурын түлэгдэж харласан хэсэг, шонтой контактын элэгдэл болон "
                    "кабелийн хөргөлтийг засварын ажилтнаар шалгуулна. Шаардлагатай бол "
                    "кабелийг солино."
                ),
            ],
            "桩体内部过温告警": [
                "Цэнэглэгчийн доторх температур хэт өндөр",
                (
                    "Хөргөх сэнс эргэж байгаа эсэхийг шалгаж, шүүлтүүр бөглөсөн тоос, хөвөн "
                    "ширхэгийг цэвэрлэнэ."
                ),
            ],
            "电池反接/BMS通信异常": [
                "Зайны туйл солигдсон эсвэл BMS-тэй холбоо доголдсон",
                (
                    "Машины бүртгэлтэй тулган анхны холболтын солилцоо болон туслах "
                    "тэжээлийг шалгана. Залгуурын CC1/S+/S- шон дотогш суусан эсвэл "
                    "исэлдсэн эсэхийг үзнэ."
                ),
            ],
            "接地故障/PE线异常": [
                ("Газардуулга эсвэл PE хамгаалалтын дамжуулагчийн гэмтэл"),
                (
                    "Эрх бүхий цахилгаанчнаар хуваарилах самбарын PE холболт суларсан "
                    "эсэхийг шалгуулж, газардуулгын эсэргүүцэл зөвшөөрөгдөх хэмжээнээс "
                    "хэтэрсэн эсэхийг хэмжүүлнэ."
                ),
            ],
            "交流输入过压/欠压保护": [
                ("Хувьсах гүйдлийн оролтын хүчдэл ихсэх эсвэл буурахаас хамгаалсан"),
                (
                    "Одоохондоо төхөөрөмжийг задлахгүй. Оройн оргил ачааллын үед самбарын "
                    "оролтын хүчдэлийг цахилгаанчнаар хэмжүүлж, хэлбэлзлийг шалгаад "
                    "цахилгаан түгээх байгууллагатай холбогдоно."
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "Оролтын фаз тасарсан эсвэл дотоод шинийн гэмтэл",
                (
                    "Станцын ерөнхий самбар дээр гурван фаз бүрэн байгаа эсэх, саармаг "
                    "утасны холболт суларсан эсэхийг цахилгаанчнаар шалгуулна."
                ),
            ],
            "充电枪电子锁故障": [
                "Цэнэглэх залгуурын цахилгаан түгжээ гэмтсэн",
                (
                    "Түгжээний хөдөлгүүр гацсан эсэх, бичил унтраалга эвдэрсэн эсэхийг "
                    "шалгана. Шаардлагатай бол залгуурын угсрааг солино."
                ),
            ],
            "车桩通信握手失败": [
                "Машин ба цэнэглэгчийн анхны холбоо тогтсонгүй",
                (
                    "Залгуурын CP/CC дохионы шон элэгдсэн эсэх, ус орсон эсэх, механик "
                    "түгжээ хугарсан эсэхийг шалгана."
                ),
            ],
            "接地/漏电保护异常": [
                ("Газардуулга эсвэл гүйдэл алдагдлын хамгаалалт доголдсон"),
                (
                    "Станцын хуваарилах сүлжээний газардуулга найдвартай эсэх, цэнэглэх "
                    "кабелийн тусгаарлагч бүрэн эсэхийг цахилгаанчнаар шалгуулна."
                ),
            ],
            "设备过温保护": [
                "Хэт халалтын хамгаалалт ажилласан",
                (
                    "Хөргөх агаарын сувгийг цэвэрлэж, сэнс эргэж байгаа эсэх болон "
                    "залгуурын температур мэдрэгчийг шалгана."
                ),
            ],
            "桩端内部控制/硬件异常": [
                "Цэнэглэгчийн дотоод удирдлага эсвэл тоноглолын гэмтэл",
                (
                    "Эхлээд суулгагдсан программын хувилбаруудыг харьцуулна. Ганц цэнэглэгч "
                    "дээр алдаа давтагдвал үндсэн удирдлагын хавтан, чадлын модулиудыг "
                    "шалгана."
                ),
            ],
            "本地白名单/其他协议告警": [
                ("Дотоод зөвшөөрлийн жагсаалт эсвэл протоколын анхааруулга"),
                (
                    "Төв системээс ирсэн нэвтрэх зөвшөөрлийн тохиргоо төхөөрөмжийн "
                    "программын хувилбартай нийцэж буй эсэхийг шалгана."
                ),
            ],
            "输出过流保护": [
                "Гаралтын хэт гүйдлийн хамгаалалт ажилласан",
                (
                    "Хөрөнгийн бүртгэл дэх нэрлэсэн гүйдлийг хэмжсэн гаралтын гүйдэлтэй "
                    "харьцуулна. Тохиргоо зөрсөн эсвэл чадлын модулийн гүйдэл тохируулга "
                    "доголдсон эсэхийг шалгана."
                ),
            ],
            "输入/输出电压异常": [
                "Оролт эсвэл гаралтын хүчдэл хэвийн бус",
                (
                    "Станцын тэжээлийн чанарыг цахилгаанчнаар шалгуулна. Оргил ачааллын "
                    "үеийн хүчдэлийн уналт, хэт хүчдэлд онцгой анхаарна."
                ),
            ],
            "计量电表故障": [
                "Эрчим хүчний тоолуур гэмтсэн",
                ("Тоолуурын холбоо болон заалт зөв эсэхийг шалгана. Шаардлагатай бол засварлах буюу солино."),
            ],
            "功率开关/接触器故障": [
                "Чадлын унтраалга эсвэл контактор гэмтсэн",
                (
                    "Тохирох солих эд анги авч очно. Үндсэн хэлхээний реле эсвэл контактор "
                    "наалдсан, залгагдахгүй болсон эсэхийг мэргэжлийн техникчээр шалгуулна."
                ),
            ],
            "物联网无线信号弱": [
                "Үүрэн холбооны дохио сул",
                (
                    "Станцын бусад төхөөрөмжийн дохиотой харьцуулна. 4G антенны холболт, "
                    "SIM картын дата эрхийг шалгаж, шаардлагатай бол гадна антенн "
                    "суурилуулна."
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("CP удирдлагын дохио доголдсон эсвэл AC газардуулгын өөрийн шалгалт анхааруулсан"),
                (
                    "Эхлээд самбарын PE холболт суларсан эсэхийг цахилгаанчнаар шалгуулна. "
                    "Дараа нь залгуур чийг авсан эсвэл исэлдсэн эсэхийг үзнэ."
                ),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("Эхлэх үеийн хүлээлт дууссан: залгуур дутуу суусан эсвэл машин хариулаагүй"),
                (
                    "Механик түгжээ болон шон элэгдсэн, бохирдсон эсэхийг шалгана. Жолоочид "
                    "залгуурыг тултал суулгахыг сануулна."
                ),
            ],
            "充电异常中止（无电流输出）": [
                "Гаралтын гүйдэлгүй тул цэнэглэлт тасарсан",
                (
                    "Машин өөрөө цэнэг авахаас татгалзсан эсэхийг эхэлж тогтооно. Нэг "
                    "залгуур дээр гүйдэлгүй байдал давтагдвал контакторын контакт түлэгдсэн "
                    "эсэхийг шалгана."
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("Төв системтэй холбоо тасарсан эсвэл тогтмол дохио ирээгүйгээс цэнэглэлт зогссон"),
                (
                    "Холбоо тасарсан хугацааг цэнэглэлт зогссон цагтай тулгана. Үүрэн "
                    "холбооны дохио болон антенны холболтыг шалгана."
                ),
            ],
            "急停按钮按下导致订单中止": [
                "Ослын товч дарснаас цэнэглэлт тасарсан",
                (
                    "Ослын товч дарсан шалтгааныг тогтооно. Аюулгүй байдлыг баталгаажуулсны "
                    "дараа л газар дээрх ажилтнаар товчийг суллуулна."
                ),
            ],
            "绝缘异常导致订单中止": [
                "Тусгаарлалтын гэмтлээс цэнэглэлт тасарсан",
                (
                    "Цэнэглэх кабелийн тусгаарлагч гэмтсэн эсэхийг шалгаж, зөвхөн тухайн "
                    "машины тусгаарлалт доголдсон байх боломжийг нягтална."
                ),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "Цэнэглэгчийн дотоод гэмтлээс цэнэглэлт тасарсан",
                (
                    "Ижил цагт гарсан дохиогоор модуль, контактор эсвэл хэт халалтын аль нь "
                    "шалтгаан болсныг тогтоосны дараа сэлбэг бэлтгэнэ."
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "Цэнэглэх үед машин гэнэт салсан",
                (
                    "Залгуурыг зориуд салгасан эсэхийг лавлана. Түгжээ суларсан эсвэл "
                    "хугарснаар удирдлагын дохио тасарсан эсэхийг шалгана."
                ),
            ],
            "场站突发停电导致订单中止": [
                "Станцын цахилгаан тасарснаас цэнэглэлт зогссон",
                (
                    "Бусад цэнэглэгчийн тэжээл зэрэг тасарсан эсэхийг шалгана. Тэжээл "
                    "сэргэсэн эсэхийг талбайн захиргаа эсвэл цахилгаан түгээгчээс тодруулна."
                ),
            ],
            "设备异常重启导致订单中止": [
                "Цэнэглэгч гэнэт дахин ассанаас цэнэглэлт тасарсан",
                (
                    "Ижил хувилбарын программтай бусад төхөөрөмж гэнэт дахин ассан эсэхийг "
                    "нягталж, дотоод туслах тэжээлийн тогтвортой байдлыг шалгана."
                ),
            ],
        },
    },
    "th": {
        "labels": {
            "现场排查": "ตรวจสอบที่สถานี",
            "需带备件": "นำอะไหล่ไปด้วย",
            "无需备件": "ไม่ต้องเตรียมอะไหล่",
            "硬件本体故障": "ชิ้นส่วนอุปกรณ์ขัดข้อง",
            "单桩网络通信异常": "เครือข่ายขัดข้องเฉพาะตู้ชาร์จ",
            "场站级共因异常": "ปัญหาจากระบบที่ใช้ร่วมกันในสถานี",
            "额定参数配置偏差": "ค่าพิกัดที่ตั้งไว้คลาดเคลื่อน",
            "固件版本或协议批次异常": ("ความผิดปกติในกลุ่มที่ใช้เฟิร์มแวร์หรือโพรโทคอลเดียวกัน"),
            "证据不足/未知原因": "หลักฐานไม่พอที่จะระบุสาเหตุ",
        },
        "unknown_fault": "รหัสขัดข้องที่ยังไม่มีในรายการ",
        "unknown_stop": "รหัสหยุดชาร์จที่ยังไม่มีในรายการ",
        "code": "รหัสเดิม",
        "units": [
            "วินาที",
            "นาที",
            "ชั่วโมง",
            "วัน",
        ],
        "approx": "ประมาณ",
        "entries": {
            "急停按钮动作故障": [
                "ปุ่มหยุดฉุกเฉินถูกกด",
                ("ให้เจ้าหน้าที่สถานีตรวจสอบเหตุที่กดปุ่ม เมื่อยืนยันว่าปลอดภัยแล้ว จึงหมุนปลดปุ่มตามคู่มือของเครื่อง"),
            ],
            "无可用整流模块": [
                "ไม่มีโมดูลเรียงกระแสพร้อมใช้งาน",
                (
                    "เตรียมโมดูลเรียงกระแสรุ่นเดียวกัน ให้ช่างผู้ชำนาญตรวจไฟเข้ากระแสสลับ "
                    "เบรกเกอร์ต้นทาง และการสื่อสารของโมดูลก่อนเปลี่ยน"
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "ปุ่มหรือวงจรหยุดฉุกเฉินขัดข้อง",
                ("ให้ช่างผู้ชำนาญตรวจสวิตช์หยุดฉุกเฉิน และตรวจจุดต่อสายในวงจรควบคุมว่าหลวมหรือไม่"),
            ],
            "电表通信故障": [
                "มิเตอร์สื่อสารไม่ได้",
                ("ให้ช่างตรวจสาย RS485 ระหว่างมิเตอร์กับแผงควบคุมหลัก และเปลี่ยนมิเตอร์หากจำเป็น"),
            ],
            "读卡器通信故障": [
                "เครื่องอ่านบัตรสื่อสารไม่ได้",
                ("ตรวจว่าผู้ใช้ยังเริ่มชาร์จด้วยคิวอาร์โค้ดได้หรือไม่ หากจำเป็นต้องใช้บัตร ให้ตรวจสายแพหรือเปลี่ยนแผงวงจรอ่านบัตร"),
            ],
            "屏幕通信故障": [
                "จอแสดงผลสื่อสารไม่ได้",
                "ให้ช่างตรวจสายแพของจอแสดงผล หากจำเป็น ให้เปลี่ยนชุดจอ",
            ],
            "直流接触器故障（粘连/拒动）": [
                "คอนแทกเตอร์กระแสตรงค้างหรือไม่ทำงาน",
                ("ห้ามฝืนเปิดใช้งาน ให้ช่างผู้ชำนาญตรวจคอนแทกเตอร์กระแสตรง และเปลี่ยนหากหน้าสัมผัสไหม้หรือเชื่อมติดกัน"),
            ],
            "绝缘检测故障/告警": [
                "ระบบตรวจฉนวนขัดข้องหรือแจ้งเตือน",
                (
                    "แยกให้ออกว่าเกิดกับรถคันเดียวหรือหลายคัน หากหลายคันพบอาการเดียวกัน "
                    "ให้ตรวจว่าสายชาร์จชำรุดหรือชื้น และตรวจโมดูลวัดฉนวน"
                ),
            ],
            "急停/门禁开关打开": [
                "วงจรหยุดฉุกเฉินหรือสวิตช์ประตูเปิดอยู่",
                ("ให้เจ้าหน้าที่ตรวจความปลอดภัยและปิดล็อกประตูตู้ให้แน่น หากยังแจ้งเตือน ให้ตรวจสวิตช์แม่เหล็กที่ประตู"),
            ],
            "充电枪温度过高告警": [
                "หัวชาร์จร้อนเกินไป",
                ("ให้ช่างตรวจรอยไหม้ดำที่หัวชาร์จ การสึกของขั้วสัมผัส และการระบายความร้อนของสาย เปลี่ยนสายหากจำเป็น"),
            ],
            "桩体内部过温告警": [
                "อุณหภูมิภายในตู้สูงเกินไป",
                ("ตรวจว่าพัดลมระบายความร้อนหยุดหมุนหรือไม่ และทำความสะอาดฝุ่นกับเส้นใยที่อุดตันแผ่นกรอง"),
            ],
            "电池反接/BMS通信异常": [
                "แบตเตอรี่กลับขั้วหรือการสื่อสารกับ BMS ขัดข้อง",
                (
                    "ใช้บันทึกของรถตรวจการเริ่มเชื่อมต่อกับตู้และไฟเลี้ยงเสริม ตรวจขั้ว "
                    "CC1/S+/S- ของหัวชาร์จว่าจมหรือมีคราบออกไซด์หรือไม่"
                ),
            ],
            "接地故障/PE线异常": [
                "ระบบสายดินหรือสายป้องกัน PE ขัดข้อง",
                ("ให้ช่างไฟฟ้าที่มีคุณสมบัติตรวจจุดต่อสาย PE ที่ตู้จ่ายไฟ วัดความต้านทานดินและเทียบกับเกณฑ์ที่อนุญาต"),
            ],
            "交流输入过压/欠压保护": [
                "ระบบป้องกันแรงดันไฟสลับขาเข้าสูงหรือต่ำเกิน",
                (
                    "ยังไม่ต้องถอดตู้ ให้ช่างไฟฟ้าวัดแรงดันขาเข้าที่แผงจ่ายไฟช่วงใช้ไฟสูงสุดในตอนเย็น "
                    "ตรวจความผันผวนและประสานการไฟฟ้า"
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "ไฟสลับขาเข้าขาดเฟสหรือบัสภายในขัดข้อง",
                ("ให้ช่างไฟฟ้าตรวจว่าไฟเข้าสามเฟสที่ตู้จ่ายไฟหลักมาครบ และตรวจว่าขั้วสายนิวทรัลหลวมหรือไม่"),
            ],
            "充电枪电子锁故障": [
                "กลอนล็อกไฟฟ้าของหัวชาร์จขัดข้อง",
                ("ตรวจว่ามอเตอร์ล็อกติดขัดหรือไมโครสวิตช์เสียหรือไม่ หากจำเป็น ให้เปลี่ยนชุดหัวชาร์จ"),
            ],
            "车桩通信握手失败": [
                "รถกับตู้ชาร์จเริ่มสื่อสารกันไม่ได้",
                ("ตรวจขั้วสัญญาณ CP/CC ว่าสึกหรือมีน้ำเข้า และตรวจว่าสลักยึดหัวชาร์จหักหรือไม่"),
            ],
            "接地/漏电保护异常": [
                "ระบบสายดินหรืออุปกรณ์ป้องกันไฟรั่วขัดข้อง",
                ("ให้ช่างไฟฟ้าตรวจการต่อลงดินของระบบจ่ายไฟสถานี และตรวจสภาพฉนวนของสายชาร์จ"),
            ],
            "设备过温保护": [
                "ระบบป้องกันอุณหภูมิสูงทำงาน",
                ("ทำความสะอาดช่องระบายความร้อน ตรวจว่าพัดลมหมุน และตรวจหัววัดอุณหภูมิที่หัวชาร์จ"),
            ],
            "桩端内部控制/硬件异常": [
                "วงจรควบคุมหรืออุปกรณ์ภายในตู้ขัดข้อง",
                ("เปรียบเทียบรุ่นเฟิร์มแวร์ก่อน หากอาการเกิดซ้ำเฉพาะตู้เดียว ให้ตรวจแผงควบคุมหลักและโมดูลกำลัง"),
            ],
            "本地白名单/其他协议告警": [
                "คำเตือนจากรายชื่อผู้ได้รับอนุญาตในตู้หรือจากโพรโทคอล",
                ("ตรวจว่าค่ากำหนดสิทธิ์ที่ระบบส่วนกลางส่งมา ใช้ได้กับเฟิร์มแวร์รุ่นที่ติดตั้งอยู่หรือไม่"),
            ],
            "输出过流保护": [
                "ระบบป้องกันกระแสขาออกเกินทำงาน",
                ("เทียบกระแสพิกัดในทะเบียนอุปกรณ์กับกระแสขาออกที่วัดได้ ตรวจว่าตั้งค่าผิดหรือโมดูลกำลังควบคุมกระแสไม่ได้"),
            ],
            "输入/输出电压异常": [
                "แรงดันขาเข้าหรือขาออกผิดปกติ",
                ("ให้ช่างไฟฟ้าตรวจคุณภาพไฟฟ้าที่สถานี โดยเน้นแรงดันตกหรือแรงดันเกินในช่วงที่ใช้ไฟมาก"),
            ],
            "计量电表故障": [
                "มิเตอร์วัดพลังงานขัดข้อง",
                ("ตรวจทั้งการสื่อสารและค่าที่มิเตอร์วัดได้ ซ่อมหรือเปลี่ยนมิเตอร์หากจำเป็น"),
            ],
            "功率开关/接触器故障": [
                "สวิตช์กำลังหรือคอนแทกเตอร์ขัดข้อง",
                (
                    "นำอุปกรณ์สวิตชิ่งรุ่นที่ใช้แทนกันได้ไปด้วย "
                    "ให้ช่างผู้ชำนาญตรวจรีเลย์หรือคอนแทกเตอร์หลัก "
                    "ว่าหน้าสัมผัสติดกันหรือไม่ยอมทำงาน"
                ),
            ],
            "物联网无线信号弱": [
                "สัญญาณเครือข่ายมือถืออ่อน",
                ("เทียบระดับสัญญาณกับตู้อื่นในสถานี ตรวจจุดต่อเสาอากาศ 4G และโควตาข้อมูลของซิม ติดตั้งเสาอากาศภายนอกหากจำเป็น"),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("สัญญาณควบคุม CP ผิดปกติหรือการทดสอบสายดิน AC แจ้งเตือน"),
                ("ให้ช่างไฟฟ้าตรวจจุดต่อสาย PE ที่แผงจ่ายไฟก่อนว่าหลวมหรือไม่ จากนั้นตรวจความชื้นและคราบออกไซด์ที่หัวชาร์จ"),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("เริ่มชาร์จไม่ทันกำหนด เพราะหัวชาร์จเสียบไม่สุดหรือรถไม่ตอบสนอง"),
                ("ตรวจสลักล็อกและขั้วสัมผัสว่าสึกหรือมีคราบสกปรกหรือไม่ แจ้งผู้ขับให้เสียบหัวชาร์จจนสุด"),
            ],
            "充电异常中止（无电流输出）": [
                "หยุดชาร์จผิดปกติเพราะไม่มีกระแสขาออก",
                (
                    "ตรวจให้แน่ใจก่อนว่ารถไม่ได้ปฏิเสธการรับไฟ "
                    "หากหัวชาร์จเดิมไม่จ่ายกระแสซ้ำ ให้ตรวจหน้าสัมผัสคอนแทกเตอร์ว่ามีรอยไหม้"
                    "หรือไม่"
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("ขาดการเชื่อมต่อกับระบบกลาง หรือระบบสั่งหยุดเพราะไม่ได้รับสัญญาณยืนยันสถานะ"),
                ("เทียบช่วงขาดการเชื่อมต่อกับเวลาที่หยุดชาร์จ ตรวจสัญญาณเครือข่ายของซิมและจุดต่อเสาอากาศ"),
            ],
            "急停按钮按下导致订单中止": [
                "การชาร์จสิ้นสุดเพราะมีผู้กดปุ่มหยุดฉุกเฉิน",
                ("ตรวจสอบว่าเหตุใดจึงมีการกดปุ่ม ให้เจ้าหน้าที่ปลดปุ่มหยุดฉุกเฉินหลังจากยืนยันความปลอดภัยแล้วเท่านั้น"),
            ],
            "绝缘异常导致订单中止": [
                "การชาร์จสิ้นสุดเพราะฉนวนผิดปกติ",
                ("ตรวจฉนวนของสายชาร์จว่าชำรุดหรือไม่ และแยกสาเหตุที่อาจเกิดจากฉนวนของรถเพียงคันเดียว"),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "การชาร์จสิ้นสุดเพราะอุปกรณ์ภายในตู้ขัดข้อง",
                ("เทียบการแจ้งเตือนในเวลาเดียวกัน เพื่อแยกระหว่างปัญหาที่โมดูล คอนแทกเตอร์ หรือความร้อนสูง แล้วจึงเตรียมอะไหล่"),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "รถหลุดจากการเชื่อมต่อโดยไม่คาดคิดระหว่างชาร์จ",
                ("ตรวจว่ามีผู้ตั้งใจถอดหัวชาร์จหรือไม่ ตรวจว่าสลักล็อกหลวมหรือหักจนสัญญาณควบคุมขาดหายหรือไม่"),
            ],
            "场站突发停电导致订单中止": [
                "การชาร์จสิ้นสุดเพราะสถานีไฟดับกะทันหัน",
                ("ตรวจว่าตู้อื่นในสถานีไฟดับพร้อมกันหรือไม่ ยืนยันการจ่ายไฟกลับกับผู้ดูแลพื้นที่หรือการไฟฟ้า"),
            ],
            "设备异常重启导致订单中止": [
                "การชาร์จสิ้นสุดเพราะตู้เริ่มระบบใหม่โดยไม่คาดคิด",
                ("ตรวจว่าตู้ที่ใช้เฟิร์มแวร์รุ่นเดียวกันรีสตาร์ตผิดปกติหรือไม่ และตรวจความเสถียรของไฟเลี้ยงเสริมภายในตู้"),
            ],
        },
    },
    "km": {
        "labels": {
            "现场排查": "ពិនិត្យនៅទីតាំង",
            "需带备件": "យកគ្រឿងបន្លាស់ទៅជាមួយ",
            "无需备件": "មិនត្រូវការគ្រឿងបន្លាស់",
            "硬件本体故障": "គ្រឿងបង្គុំក្នុងឧបករណ៍ខូច",
            "单桩网络通信异常": "បញ្ហាបណ្ដាញនៅម៉ាស៊ីនសាកតែមួយ",
            "场站级共因异常": "មូលហេតុរួមនៅក្នុងស្ថានីយ",
            "额定参数配置偏差": "ការកំណត់មិនត្រូវនឹងតម្លៃកំណត់របស់ឧបករណ៍",
            "固件版本或协议批次异常": "បញ្ហាក្នុងក្រុមដែលប្រើកម្មវិធីបង្កប់ ឬពិធីការដូចគ្នា",
            "证据不足/未知原因": "មិនទាន់មានភស្តុតាងគ្រប់គ្រាន់ដើម្បីកំណត់មូលហេតុ",
        },
        "unknown_fault": "កូដបញ្ហាដែលមិនមានក្នុងបញ្ជី",
        "unknown_stop": "កូដបញ្ឈប់ដែលមិនមានក្នុងបញ្ជី",
        "code": "កូដដើម",
        "units": [
            "វិនាទី",
            "នាទី",
            "ម៉ោង",
            "ថ្ងៃ",
        ],
        "approx": "ប្រហែល",
        "entries": {
            "急停按钮动作故障": [
                "ប៊ូតុងបញ្ឈប់បន្ទាន់ត្រូវបានចុច",
                (
                    "សួរបុគ្គលិកនៅស្ថានីយថា ហេតុអ្វីបានជាចុចប៊ូតុង។ "
                    "លុះត្រាតែបញ្ជាក់ថាមានសុវត្ថិភាព ទើបបង្វិលប៊ូតុងដើម្បីដោះវា "
                    "តាមសៀវភៅណែនាំ។"
                ),
            ],
            "无可用整流模块": [
                "មិនមានម៉ូឌុលបម្លែងភ្លើង AC ទៅ DC ដែលអាចប្រើបាន",
                (
                    "យកម៉ូឌុលម៉ូដែលដូចគ្នាទៅជាមួយ។ មុននឹងប្ដូរ "
                    "ឱ្យអ្នកបច្ចេកទេសជំនាញពិនិត្យភ្លើង AC ចូល ឧបករណ៍កាត់ចរន្តនៅខាងប្រភព "
                    "និងការទាក់ទងរបស់ម៉ូឌុល។"
                ),
            ],
            "急停按钮故障（备用/回路异常）": [
                "ប៊ូតុង ឬសៀគ្វីបញ្ឈប់បន្ទាន់មានបញ្ហា",
                ("ឱ្យអ្នកបច្ចេកទេសជំនាញពិនិត្យកុងតាក់បញ្ឈប់បន្ទាន់ និងរកមើលខ្សែរលុងក្នុងសៀគ្វីបញ្ជា។"),
            ],
            "电表通信故障": [
                "ដាច់ទំនាក់ទំនងជាមួយកុងទ័រ",
                ("ឱ្យក្រុមថែទាំពិនិត្យខ្សែ RS485 រវាងកុងទ័រ និងបន្ទះបញ្ជាមេ។ ប្ដូរកុងទ័រប្រសិនបើចាំបាច់។"),
            ],
            "读卡器通信故障": [
                "ដាច់ទំនាក់ទំនងជាមួយម៉ាស៊ីនអានកាត",
                (
                    "សាកមើលថា អាចចាប់ផ្ដើមសាកដោយស្កេនកូដ QR បានឬទេ។ បើចាំបាច់ត្រូវប្រើកាត "
                    "សូមពិនិត្យខ្សែបន្ទះស្ដើង ឬប្ដូរបន្ទះសៀគ្វីអានកាត។"
                ),
            ],
            "屏幕通信故障": [
                "ដាច់ទំនាក់ទំនងជាមួយអេក្រង់",
                ("ឱ្យក្រុមថែទាំពិនិត្យខ្សែបន្ទះស្ដើងរបស់អេក្រង់។ ប្ដូរសំណុំអេក្រង់ប្រសិនបើចាំបាច់។"),
            ],
            "直流接触器故障（粘连/拒动）": [
                "កុងតាក់ទ័រ DC ជាប់ ឬមិនដំណើរការ",
                ("ហាមបង្ខំឱ្យម៉ាស៊ីនបន្តដំណើរការ។ ឱ្យអ្នកជំនាញពិនិត្យកុងតាក់ទ័រ DC ហើយប្ដូរវា ប្រសិនបើចំណុចប៉ះឆេះ ឬរលាយជាប់គ្នា។"),
            ],
            "绝缘检测故障/告警": [
                "ការព្រមាន ឬបញ្ហាក្នុងប្រព័ន្ធត្រួតពិនិត្យអ៊ីសូឡង់",
                (
                    "បញ្ជាក់ថាការព្រមានកើតជាមួយរថយន្តមួយ ឬច្រើនគ្រឿង។ បើកើតជាមួយច្រើនគ្រឿង "
                    "សូមពិនិត្យថាខ្សែសាកខូច ឬសើម ហើយពិនិត្យម៉ូឌុលត្រួតពិនិត្យអ៊ីសូឡង់។"
                ),
            ],
            "急停/门禁开关打开": [
                "សៀគ្វីបញ្ឈប់បន្ទាន់ ឬកុងតាក់ទ្វារបើកចំហ",
                ("ឱ្យបុគ្គលិកបញ្ជាក់ថាមានសុវត្ថិភាព រួចបិទទ្វារទូឱ្យជាប់សោ។ បើនៅតែមានការព្រមាន សូមពិនិត្យកុងតាក់ម៉ាញេទិកនៅទ្វារ។"),
            ],
            "充电枪温度过高告警": [
                "ក្បាលដោតសាកក្ដៅខ្លាំងពេក",
                ("ឱ្យក្រុមថែទាំរកស្នាមឆេះខ្មៅ និងជើងដោតដែលសឹក ហើយពិនិត្យការបញ្ចុះកម្ដៅរបស់ខ្សែ។ ប្ដូរខ្សែសាកប្រសិនបើចាំបាច់។"),
            ],
            "桩体内部过温告警": [
                "សីតុណ្ហភាពក្នុងទូម៉ាស៊ីនសាកខ្ពស់ពេក",
                ("ពិនិត្យថាកង្ហារនៅវិលឬទេ។ សម្អាតធូលី និងសរសៃដែលស្ទះសំណាញ់ចម្រោះ។"),
            ],
            "电池反接/BMS通信异常": [
                "អាគុយតភ្ជាប់បញ្ច្រាសប៉ូល ឬការទាក់ទងជាមួយ BMS មានបញ្ហា",
                (
                    "ផ្ទៀងផ្ទាត់កំណត់ត្រារថយន្ត ដើម្បីពិនិត្យការភ្ជាប់ទំនាក់ទំនងដំបូង "
                    "និងប្រភពភ្លើងជំនួយ។ ពិនិត្យជើង CC1/S+/S- របស់ក្បាលដោត ថាស្រុតចូលក្នុង "
                    "ឬឡើងអុកស៊ីតឬទេ។"
                ),
            ],
            "接地故障/PE线异常": [
                "ការតភ្ជាប់ដី ឬខ្សែការពារ PE មានបញ្ហា",
                ("ឱ្យជាងអគ្គិសនីដែលមានអាជ្ញាបណ្ណ ពិនិត្យថាខ្សែ PE នៅទូចែកចាយរលុងឬទេ ហើយវាស់ថារេស៊ីស្តង់ដីលើសកម្រិតអនុញ្ញាតឬទេ។"),
            ],
            "交流输入过压/欠压保护": [
                ("ប្រព័ន្ធការពារបានដំណើរការ ដោយសារតង់ស្យុង AC ចូលខ្ពស់ ឬទាបពេក"),
                (
                    "កុំទាន់រុះរើម៉ាស៊ីន។ ឱ្យជាងអគ្គិសនីវាស់តង់ស្យុងនៅទូចែកចាយ "
                    "ពេលប្រើភ្លើងច្រើននៅពេលល្ងាច ពិនិត្យការប្រែប្រួល "
                    "និងទាក់ទងអ្នកផ្គត់ផ្គង់អគ្គិសនី។"
                ),
            ],
            "交流输入缺相/内部总线异常": [
                "ភ្លើង AC ចូលបាត់ហ្វាស ឬបណ្ដាញតភ្ជាប់ខាងក្នុងមានបញ្ហា",
                ("ឱ្យជាងអគ្គិសនីពិនិត្យថា ភ្លើងចូលទូចែកចាយមេគ្រប់បីហ្វាស និងខ្សែណឺតមិនរលុង។"),
            ],
            "充电枪电子锁故障": [
                "សោអគ្គិសនីរបស់ក្បាលដោតសាកមានបញ្ហា",
                ("ពិនិត្យថាម៉ូទ័រសោគាំង ឬកុងតាក់តូចខូចឬទេ។ ប្ដូរសំណុំក្បាលដោតប្រសិនបើចាំបាច់។"),
            ],
            "车桩通信握手失败": [
                "រថយន្ត និងម៉ាស៊ីនសាកមិនអាចបង្កើតទំនាក់ទំនងដំបូង",
                ("ពិនិត្យជើងសញ្ញា CP/CC ថាសឹក ឬមានទឹកជ្រាបចូលឬទេ និងពិនិត្យថាគន្លឹះចាប់មិនបាក់។"),
            ],
            "接地/漏电保护异常": [
                "ការតភ្ជាប់ដី ឬការការពារចរន្តឆ្លងមានបញ្ហា",
                ("ឱ្យជាងអគ្គិសនីពិនិត្យការតភ្ជាប់ដីរបស់ប្រព័ន្ធចែកចាយនៅស្ថានីយ និងស្រទាប់អ៊ីសូឡង់របស់ខ្សែសាក។"),
            ],
            "设备过温保护": [
                "ប្រព័ន្ធការពារកម្ដៅខ្ពស់បានដំណើរការ",
                ("សម្អាតផ្លូវខ្យល់ត្រជាក់ ពិនិត្យថាកង្ហារវិល និងសាកល្បងឧបករណ៍វាស់សីតុណ្ហភាពនៅក្បាលដោត។"),
            ],
            "桩端内部控制/硬件异常": [
                "សៀគ្វីបញ្ជា ឬគ្រឿងបង្គុំខាងក្នុងម៉ាស៊ីនសាកមានបញ្ហា",
                ("ដំបូងប្រៀបធៀបកំណែកម្មវិធីបង្កប់។ បើម៉ាស៊ីនតែមួយបន្តរាយការណ៍បញ្ហា សូមពិនិត្យបន្ទះបញ្ជាមេ និងម៉ូឌុលថាមពល។"),
            ],
            "本地白名单/其他协议告警": [
                ("ការព្រមានពីបញ្ជីអនុញ្ញាតក្នុងម៉ាស៊ីន ឬពីពិធីការទំនាក់ទំនង"),
                ("ពិនិត្យថាការកំណត់សិទ្ធិដែលប្រព័ន្ធកណ្ដាលបញ្ជូនមក ត្រូវគ្នានឹងកំណែកម្មវិធីបង្កប់ដែលបានដំឡើងឬទេ។"),
            ],
            "输出过流保护": [
                "ប្រព័ន្ធការពារចរន្តចេញលើសបានដំណើរការ",
                (
                    "ប្រៀបធៀបចរន្តកំណត់ក្នុងបញ្ជីទ្រព្យសកម្ម ជាមួយចរន្តចេញដែលវាស់បាន។ "
                    "ពិនិត្យរកការកំណត់ខុស ឬម៉ូឌុលថាមពលដែលមិនអាចគ្រប់គ្រងចរន្ត។"
                ),
            ],
            "输入/输出电压异常": [
                "តង់ស្យុងចូល ឬចេញមិនប្រក្រតី",
                ("ឱ្យជាងអគ្គិសនីពិនិត្យគុណភាពភ្លើងនៅស្ថានីយ។ ផ្ដោតលើការធ្លាក់ ឬកើនតង់ស្យុងខ្លាំង ពេលមានតម្រូវការភ្លើងខ្ពស់។"),
            ],
            "计量电表故障": [
                "កុងទ័រវាស់ថាមពលមានបញ្ហា",
                ("ពិនិត្យទាំងទំនាក់ទំនងរបស់កុងទ័រ និងតម្លៃដែលវាវាស់បាន។ ជួសជុល ឬប្ដូរកុងទ័រប្រសិនបើចាំបាច់។"),
            ],
            "功率开关/接触器故障": [
                "កុងតាក់ថាមពល ឬកុងតាក់ទ័រមានបញ្ហា",
                ("យកគ្រឿងបន្លាស់កាត់ភ្ជាប់សមស្របទៅជាមួយ។ ឱ្យអ្នកជំនាញពិនិត្យរ៉ឺឡេ ឬកុងតាក់ទ័រមេ ថាជាប់ចំណុចប៉ះ ឬមិនកាត់ភ្ជាប់ឬទេ។"),
            ],
            "物联网无线信号弱": [
                "សញ្ញាបណ្ដាញទូរសព្ទខ្សោយ",
                (
                    "ប្រៀបធៀបកម្លាំងសញ្ញាជាមួយម៉ាស៊ីនផ្សេងនៅស្ថានីយ។ ពិនិត្យខ្សែអង់តែន 4G "
                    "និងបរិមាណទិន្នន័យដែលនៅសល់លើស៊ីម។ ដំឡើងអង់តែនខាងក្រៅបើចាំបាច់។"
                ),
            ],
            "CP 控制导引异常/交流接地自检告警": [
                ("សញ្ញាបញ្ជា CP មានបញ្ហា ឬការធ្វើតេស្តដីខាង AC ចេញការព្រមាន"),
                ("ឱ្យជាងអគ្គិសនីពិនិត្យខ្សែ PE នៅទូចែកចាយជាមុន ថាតភ្ជាប់ជាប់ល្អឬទេ។ បន្ទាប់មករកសំណើម ឬស្នាមអុកស៊ីតនៅក្បាលដោត។"),
            ],
            "启动充电握手超时（插枪未到位/车端未响应）": [
                ("អស់ពេលរង់ចាំការចាប់ផ្ដើម៖ ដោតមិនស៊ប់ ឬរថយន្តមិនឆ្លើយតប"),
                ("ពិនិត្យគន្លឹះ និងជើងដោត ថាសឹក ឬប្រឡាក់ឬទេ។ រំលឹកអ្នកបើកបរឱ្យដោតក្បាលសាកចូលឱ្យស៊ប់។"),
            ],
            "充电异常中止（无电流输出）": [
                "ការសាកបានផ្អាក ដោយសារគ្មានចរន្តចេញ",
                (
                    "ដំបូងពិនិត្យថារថយន្តមិនបានបដិសេធការទទួលភ្លើង។ "
                    "បើក្បាលដោតដដែលគ្មានចរន្តម្ដងហើយម្ដងទៀត "
                    "សូមរកស្នាមឆេះនៅចំណុចប៉ះរបស់កុងតាក់ទ័រ។"
                ),
            ],
            "后台通信中断/平台主动心跳超时停机": [
                ("ដាច់ទំនាក់ទំនងប្រព័ន្ធកណ្ដាល ឬប្រព័ន្ធបញ្ឈប់ការសាក ព្រោះខកខានសញ្ញាបញ្ជាក់ស្ថានភាព"),
                ("ផ្ទៀងផ្ទាត់រយៈពេលដាច់ទំនាក់ទំនង ជាមួយម៉ោងដែលការសាកឈប់។ ពិនិត្យសញ្ញាបណ្ដាញទូរសព្ទ និងការភ្ជាប់អង់តែន។"),
            ],
            "急停按钮按下导致订单中止": [
                "ការសាកបានផ្អាក ដោយសារមានអ្នកចុចប៊ូតុងបញ្ឈប់បន្ទាន់",
                ("ស្វែងរកមូលហេតុដែលចុចប៊ូតុង។ ឱ្យបុគ្គលិកដោះប៊ូតុងវិញ តែក្រោយពេលបញ្ជាក់ថាមានសុវត្ថិភាពប៉ុណ្ណោះ។"),
            ],
            "绝缘异常导致订单中止": [
                "ការសាកបានផ្អាក ដោយសារអ៊ីសូឡង់មានបញ្ហា",
                ("ពិនិត្យថាស្រទាប់អ៊ីសូឡង់នៃខ្សែសាកខូចឬទេ។ ផ្ទៀងផ្ទាត់ផងដែរថា បញ្ហាមិនមែនកើតតែពីអ៊ីសូឡង់របស់រថយន្តណាមួយ។"),
            ],
            "桩端内部故障（模块/接触器/过温）中止": [
                "ការសាកបានផ្អាក ដោយសារបញ្ហាខាងក្នុងម៉ាស៊ីនសាក",
                (
                    "ប្រើការព្រមានដែលកើតឡើងនៅពេលតែមួយ ដើម្បីបែងចែករវាងបញ្ហាម៉ូឌុល "
                    "កុងតាក់ទ័រ ឬកម្ដៅខ្ពស់។ ទើបរៀបចំគ្រឿងបន្លាស់ឱ្យត្រូវ។"
                ),
            ],
            "充电中车辆端意外断开（拔枪/导引丢失）": [
                "រថយន្តផ្ដាច់ទំនាក់ទំនងដោយមិនបានរំពឹងទុក ខណៈកំពុងសាក",
                ("បញ្ជាក់ថាមានអ្នកដកក្បាលដោតដោយចេតនាឬទេ។ ពិនិត្យថាគន្លឹះរលុង ឬបាក់ រហូតធ្វើឱ្យបាត់សញ្ញាបញ្ជាឬទេ។"),
            ],
            "场站突发停电导致订单中止": [
                "ការសាកបានផ្អាក ដោយសារដាច់ភ្លើងភ្លាមៗនៅស្ថានីយ",
                (
                    "ពិនិត្យថាម៉ាស៊ីនផ្សេងទៀតដាច់ភ្លើងនៅពេលតែមួយឬទេ។ សួរអ្នកគ្រប់គ្រងទីតាំង "
                    "ឬអ្នកផ្គត់ផ្គង់អគ្គិសនីបញ្ជាក់ថា ភ្លើងបានត្រឡប់មកវិញឬនៅ។"
                ),
            ],
            "设备异常重启导致订单中止": [
                ("ការសាកបានផ្អាក ដោយសារម៉ាស៊ីនចាប់ផ្ដើមឡើងវិញដោយមិនបានរំពឹងទុក"),
                (
                    "ពិនិត្យរកការចាប់ផ្ដើមឡើងវិញស្រដៀងគ្នា "
                    "ក្នុងម៉ាស៊ីនដែលប្រើកំណែកម្មវិធីបង្កប់ដូចគ្នា "
                    "ហើយពិនិត្យស្ថិរភាពនៃភ្លើងជំនួយខាងក្នុង។"
                ),
            ],
        },
    },
}
