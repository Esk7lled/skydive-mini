"""Offline setup UI strings. The speech recognizer can auto-detect separately."""

NAMES = {
    "en": ("English", "gb"), "no": ("Norsk bokmål", "no"), "sv": ("Svenska", "se"),
    "da": ("Dansk", "dk"), "fi": ("Suomi", "fi"), "de": ("Deutsch", "de"),
    "nl": ("Nederlands", "nl"), "fr": ("Français", "fr"), "es": ("Español", "es"),
    "pt": ("Português", "pt"), "it": ("Italiano", "it"), "pl": ("Polski", "pl"),
    "cs": ("Čeština", "cz"), "ru": ("Русский", "ru"), "tr": ("Türkçe", "tr"),
    "ar": ("العربية", "sa"), "he": ("עברית", "il"), "hi": ("हिन्दी", "in"),
    "zh": ("中文", "cn"), "ja": ("日本語", "jp"), "ko": ("한국어", "kr"),
    "id": ("Bahasa Indonesia", "id"),
}


# English names, used only to order the language picker: English first,
# then every other language alphabetically by its English name.
ENGLISH_NAMES = {
    "ar": "Arabic", "zh": "Chinese", "cs": "Czech", "da": "Danish",
    "nl": "Dutch", "fi": "Finnish", "fr": "French", "de": "German",
    "he": "Hebrew", "hi": "Hindi", "id": "Indonesian", "it": "Italian",
    "ja": "Japanese", "ko": "Korean", "no": "Norwegian", "pl": "Polish",
    "pt": "Portuguese", "ru": "Russian", "es": "Spanish", "sv": "Swedish",
    "tr": "Turkish",
}


def sort_key(code):
    return ENGLISH_NAMES.get(code, NAMES[code][0]).casefold()


ORDER = ["en"] + sorted(NAMES.keys() - {"en"}, key=sort_key)
KEYS = ("welcome pitch start language mic voice model safety back next launch save step default "
        "level test speed volume pc scan cloud custom connect download cancel recommended "
        "commands files summary updates auto speak").split()
ROWS = {
"en": "Welcome to|A fast, private AI setup for your PC.|Get started|Choose your language|Set up your microphone|Choose a voice|Choose your AI model|Safety & finish|Back|Continue|Launch Skydive|Finish|Step|Default microphone|Live level|Test|Speed|Volume|On this computer|Scan this PC|Online services|Custom provider|Connect|Download|Cancel|Recommended for this PC|Ask before running commands|Ask before sharing files|Setup summary|Check GitHub for updates|Detect speech language|Speak results",
"no": "Velkommen til|Raskt og privat KI-oppsett på PC-en din.|Kom i gang|Velg språk|Konfigurer mikrofonen|Velg en stemme|Velg KI-modell|Sikkerhet og fullføring|Tilbake|Fortsett|Start Skydive|Fullfør|Trinn|Standardmikrofon|Lydnivå|Test|Hastighet|Volum|På denne maskinen|Skann PC-en|Nettjenester|Egen leverandør|Koble til|Last ned|Avbryt|Anbefalt for PC-en|Spør før kommandoer kjøres|Spør før filer deles|Sammendrag|Se etter oppdateringer på GitHub|Oppdag talespråk|Les opp svar",
"de": "Willkommen bei|Schnelle, private KI für deinen PC.|Los geht’s|Sprache auswählen|Mikrofon einrichten|Stimme auswählen|KI-Modell auswählen|Sicherheit und Abschluss|Zurück|Weiter|Skydive starten|Fertig|Schritt|Standardmikrofon|Pegel|Testen|Tempo|Lautstärke|Auf diesem PC|PC scannen|Onlinedienste|Eigener Anbieter|Verbinden|Herunterladen|Abbrechen|Empfohlen für diesen PC|Vor Befehlen fragen|Vor der Dateifreigabe fragen|Zusammenfassung|Auf GitHub nach Updates suchen|Sprache erkennen|Antworten vorlesen",
"sv": "Välkommen till|Snabb och privat AI för din dator.|Kom igång|Välj språk|Ställ in mikrofonen|Välj röst|Välj AI-modell|Säkerhet och avslut|Tillbaka|Fortsätt|Starta Skydive|Klar|Steg|Standardmikrofon|Ljudnivå|Testa|Hastighet|Volym|På denna dator|Skanna datorn|Onlinetjänster|Egen tjänst|Anslut|Hämta|Avbryt|Rekommenderas för denna dator|Fråga innan kommandon körs|Fråga innan filer delas|Sammanfattning|Sök uppdateringar på GitHub|Identifiera talspråk|Läs upp svar",
"da": "Velkommen til|Hurtig og privat AI på din pc.|Kom i gang|Vælg sprog|Indstil mikrofonen|Vælg stemme|Vælg AI-model|Sikkerhed og afslutning|Tilbage|Fortsæt|Start Skydive|Afslut|Trin|Standardmikrofon|Lydniveau|Test|Hastighed|Lydstyrke|På denne pc|Scan pc’en|Onlinetjenester|Egen udbyder|Tilslut|Hent|Annuller|Anbefalet til din pc|Spørg før kommandoer køres|Spørg før filer deles|Oversigt|Søg efter opdateringer på GitHub|Registrer talesprog|Læs svar op",
"fi": "Tervetuloa|Nopea ja yksityinen tekoäly tietokoneellesi.|Aloita|Valitse kieli|Määritä mikrofoni|Valitse ääni|Valitse tekoälymalli|Turvallisuus ja lopetus|Takaisin|Jatka|Avaa Skydive|Valmis|Vaihe|Oletusmikrofoni|Äänitaso|Testaa|Nopeus|Voimakkuus|Tässä tietokoneessa|Etsi malleja|Verkkopalvelut|Oma palvelu|Yhdistä|Lataa|Peruuta|Suositukset|Kysy ennen komentojen suorittamista|Kysy ennen tiedostojen jakamista|Yhteenveto|Tarkista GitHub-päivitykset|Tunnista puhekieli|Lue vastaukset",
"nl": "Welkom bij|Snelle en privé-AI voor je pc.|Beginnen|Kies je taal|Microfoon instellen|Kies een stem|Kies je AI-model|Veiligheid en afronding|Terug|Verder|Skydive starten|Voltooien|Stap|Standaardmicrofoon|Geluidsniveau|Testen|Snelheid|Volume|Op deze computer|Pc scannen|Onlinediensten|Eigen aanbieder|Verbinden|Downloaden|Annuleren|Aanbevolen voor je pc|Vraag vóór opdrachten|Vraag vóór het delen van bestanden|Overzicht|Controleer GitHub op updates|Spreektaal herkennen|Antwoorden voorlezen",
"fr": "Bienvenue sur|Une IA rapide et privée pour votre PC.|Commencer|Choisissez votre langue|Régler le microphone|Choisissez une voix|Choisissez un modèle IA|Sécurité et fin|Retour|Continuer|Lancer Skydive|Terminer|Étape|Micro par défaut|Niveau sonore|Tester|Vitesse|Volume|Sur cet ordinateur|Analyser ce PC|Services en ligne|Autre fournisseur|Connexion|Télécharger|Annuler|Recommandé pour ce PC|Demander avant chaque commande|Demander avant de partager des fichiers|Récapitulatif|Rechercher les mises à jour sur GitHub|Détecter la langue parlée|Lire les réponses",
"es": "Te damos la bienvenida a|IA rápida y privada para tu PC.|Empezar|Elige tu idioma|Configura el micrófono|Elige una voz|Elige tu modelo de IA|Seguridad y fin|Atrás|Continuar|Abrir Skydive|Finalizar|Paso|Micrófono predeterminado|Nivel de audio|Probar|Velocidad|Volumen|En este equipo|Analizar PC|Servicios en línea|Otro proveedor|Conectar|Descargar|Cancelar|Recomendado para este PC|Preguntar antes de ejecutar comandos|Preguntar antes de compartir archivos|Resumen|Buscar actualizaciones en GitHub|Detectar idioma hablado|Leer respuestas",
"pt": "Boas-vindas ao|IA rápida e privada para o seu PC.|Começar|Escolha o idioma|Configure o microfone|Escolha uma voz|Escolha o modelo de IA|Segurança e conclusão|Voltar|Continuar|Abrir Skydive|Concluir|Etapa|Microfone padrão|Nível de áudio|Testar|Velocidade|Volume|Neste computador|Verificar PC|Serviços online|Outro provedor|Conectar|Baixar|Cancelar|Recomendado para este PC|Perguntar antes de executar comandos|Perguntar antes de partilhar ficheiros|Resumo|Procurar atualizações no GitHub|Identificar idioma falado|Ler respostas",
"it": "Ti diamo il benvenuto in|IA veloce e privata sul tuo PC.|Inizia|Scegli la lingua|Configura il microfono|Scegli la voce|Scegli il modello IA|Sicurezza e fine|Indietro|Continua|Avvia Skydive|Fine|Passo|Microfono predefinito|Livello audio|Prova|Velocità|Volume|Sul computer|Scansiona PC|Servizi online|Altro fornitore|Connetti|Scarica|Annulla|Consigliato per il PC|Chiedi prima di eseguire comandi|Chiedi prima di condividere file|Riepilogo|Cerca aggiornamenti su GitHub|Rileva lingua parlata|Leggi risposte",
"pl": "Witaj w|Szybka i prywatna SI na komputerze.|Zacznij|Wybierz język|Skonfiguruj mikrofon|Wybierz głos|Wybierz model SI|Bezpieczeństwo i koniec|Wstecz|Dalej|Uruchom Skydive|Zakończ|Krok|Mikrofon domyślny|Poziom dźwięku|Testuj|Tempo|Głośność|Na komputerze|Skanuj komputer|Usługi online|Inny dostawca|Połącz|Pobierz|Anuluj|Polecane na ten komputer|Pytaj przed wykonaniem poleceń|Pytaj przed udostępnianiem plików|Podsumowanie|Sprawdź aktualizacje na GitHub|Wykryj język mowy|Czytaj odpowiedzi",
"cs": "Vítejte v|Rychlá a soukromá AI pro váš počítač.|Začít|Vyberte jazyk|Nastavte mikrofon|Vyberte hlas|Vyberte model AI|Bezpečnost a dokončení|Zpět|Pokračovat|Spustit Skydive|Dokončit|Krok|Výchozí mikrofon|Úroveň zvuku|Test|Rychlost|Hlasitost|Na tomto počítači|Prohledat PC|Online služby|Jiný poskytovatel|Připojit|Stáhnout|Zrušit|Doporučeno pro váš počítač|Ptát se před spuštěním příkazů|Ptát se před sdílením souborů|Souhrn|Hledat aktualizace na GitHubu|Rozpoznat jazyk řeči|Číst odpovědi",
"ru": "Добро пожаловать в|Быстрый и конфиденциальный ИИ для ПК.|Начать|Выберите язык|Настройте микрофон|Выберите голос|Выберите модель ИИ|Безопасность и итог|Назад|Далее|Запустить Skydive|Готово|Шаг|Микрофон по умолчанию|Уровень звука|Проверить|Скорость|Громкость|На этом компьютере|Сканировать|Онлайн-сервисы|Другой сервис|Подключить|Скачать|Отмена|Рекомендуем для ПК|Спрашивать перед запуском команд|Спрашивать перед передачей файлов|Итоги настройки|Проверять обновления на GitHub|Определять язык речи|Озвучивать ответы",
"tr": "Hoş geldiniz|Bilgisayarınız için hızlı ve gizli yapay zekâ.|Başla|Dilinizi seçin|Mikrofonu ayarlayın|Ses seçin|Yapay zekâ modeli seçin|Güvenlik ve bitiş|Geri|Devam|Skydive’ı aç|Bitir|Adım|Varsayılan mikrofon|Ses seviyesi|Dene|Hız|Ses|Bu bilgisayarda|Bilgisayarı tara|Çevrimiçi hizmetler|Özel sağlayıcı|Bağlan|İndir|İptal|Bu bilgisayar için önerilen|Komut çalıştırmadan önce sor|Dosya paylaşmadan önce sor|Kurulum özeti|GitHub güncellemelerini denetle|Konuşma dilini algıla|Sonuçları oku",
"id": "Selamat datang di|AI cepat dan pribadi untuk PC Anda.|Mulai|Pilih bahasa|Atur mikrofon|Pilih suara|Pilih model AI|Keamanan dan selesai|Kembali|Lanjut|Buka Skydive|Selesai|Langkah|Mikrofon bawaan|Tingkat suara|Uji|Kecepatan|Volume|Di komputer ini|Pindai PC|Layanan daring|Penyedia lain|Hubungkan|Unduh|Batal|Rekomendasi untuk PC ini|Tanya sebelum menjalankan perintah|Tanya sebelum berbagi berkas|Ringkasan|Periksa pembaruan di GitHub|Deteksi bahasa lisan|Bacakan jawaban",
"zh": "欢迎使用|快速、私密的电脑 AI 助手。|开始|选择语言|设置麦克风|选择声音|选择 AI 模型|安全与完成|返回|继续|启动 Skydive|完成|步骤|默认麦克风|实时音量|测试|语速|音量|本机|扫描电脑|在线服务|自定义服务|连接|下载|取消|推荐模型|执行命令前询问|共享文件前询问|设置摘要|在 GitHub 检查更新|自动检测口语|朗读结果",
"ja": "ようこそ|高速でプライベートな PC 用 AI。|始める|言語を選択|マイクの設定|音声を選択|AI モデルを選択|安全設定と完了|戻る|次へ|Skydive を起動|完了|手順|既定のマイク|入力レベル|テスト|速度|音量|この PC|PC をスキャン|オンラインサービス|カスタム設定|接続|ダウンロード|キャンセル|おすすめのモデル|コマンド実行前に確認|ファイル共有前に確認|設定の概要|GitHub で更新を確認|音声の言語を検出|結果を読み上げる",
"ko": "환영합니다|PC용 빠르고 안전한 AI 설정.|시작|언어 선택|마이크 설정|음성 선택|AI 모델 선택|안전 설정 및 완료|뒤로|계속|Skydive 실행|완료|단계|기본 마이크|입력 레벨|테스트|속도|볼륨|이 컴퓨터|PC 검색|온라인 서비스|사용자 지정|연결|다운로드|취소|추천 모델|명령 실행 전 확인|파일 공유 전 확인|설정 요약|GitHub 업데이트 확인|음성 언어 감지|결과 읽기",
"hi": "स्वागत है|आपके पीसी के लिए तेज़ और निजी एआई।|शुरू करें|भाषा चुनें|माइक्रोफ़ोन सेट करें|आवाज़ चुनें|एआई मॉडल चुनें|सुरक्षा और समापन|पीछे|आगे|Skydive खोलें|समाप्त|चरण|डिफ़ॉल्ट माइक्रोफ़ोन|आवाज़ का स्तर|जाँचें|गति|आवाज़|इस कंप्यूटर पर|पीसी स्कैन करें|ऑनलाइन सेवाएँ|अन्य प्रदाता|जोड़ें|डाउनलोड|रद्द करें|अनुशंसित मॉडल|कमांड चलाने से पहले पूछें|फ़ाइल साझा करने से पहले पूछें|सेटअप सारांश|GitHub पर अपडेट जाँचें|बोली की भाषा पहचानें|नतीजे पढ़ें",
"ar": "مرحبًا بك في|ذكاء اصطناعي سريع وخاص لجهازك.|ابدأ|اختر اللغة|إعداد الميكروفون|اختر الصوت|اختر نموذج الذكاء الاصطناعي|الأمان والإنهاء|رجوع|متابعة|تشغيل Skydive|إنهاء|الخطوة|الميكروفون الافتراضي|مستوى الصوت|اختبار|السرعة|الصوت|على هذا الجهاز|فحص الجهاز|خدمات الإنترنت|مزود مخصص|اتصال|تنزيل|إلغاء|موصى به لجهازك|اسأل قبل تنفيذ الأوامر|اسأل قبل مشاركة الملفات|ملخص الإعداد|تحقق من تحديثات GitHub|اكتشاف لغة الكلام|قراءة النتائج",
"he": "ברוכים הבאים אל|בינה מלאכותית מהירה ופרטית למחשב.|התחלה|בחירת שפה|הגדרת מיקרופון|בחירת קול|בחירת מודל|בטיחות וסיום|חזרה|המשך|הפעלת Skydive|סיום|שלב|מיקרופון ברירת מחדל|רמת שמע|בדיקה|מהירות|עוצמה|במחשב הזה|סריקת המחשב|שירותים מקוונים|ספק מותאם|חיבור|הורדה|ביטול|מומלץ למחשב זה|שאל לפני הרצת פקודות|שאל לפני שיתוף קבצים|סיכום|בדיקת עדכונים ב־GitHub|זיהוי שפת הדיבור|הקראת תוצאות",
}
TEXT = {code: dict(zip(KEYS, row.split("|"), strict=True)) for code, row in ROWS.items()}
