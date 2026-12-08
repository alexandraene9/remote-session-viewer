# Remote Desktop Viewer - Proiect Retele

Aplicație distribuită client-server pentru vizualizarea la distanță a sesiunii grafice a unui utilizator.

## Descriere

Server-ul gestionează lista de utilizatori conectați și intermediază selecția și transferul imaginilor de tip screenshot de la un utilizator la altul.
Clientul poate selecta un alt utilizator și primește periodic cadre ale ecranului acestuia.

## Arhitectură

- `server.py` — server TCP concurrent care acceptă clienți, validează nume unice, ține lista de utilizatori și coordonează streaming-ul de cadre.
- `client.py` — client Tkinter GUI care se conectează la server, afișează lista de utilizatori, permite selectarea unui target și afișează cadrele primite.
- `protocol.py` — protocol simplu binar cu header JSON și payload de date binare.
- `config.py` — configurări pentru port, intervale, formate și directoare.
- `Dockerfile` — imagine server Python pentru rulare în Docker.

## Dependențe

Python 3.9 sau o versiune mai nouă.

Biblioteci Python utilizate:

- `mss` — pentru captură ecran local
- `Pillow` — pentru decodare și afișare imagine

Instalare dependențe:

```powershell
python -m pip install -r requirements.txt
```

## Rulare

### 1. Pornire server în Docker

Construiește imaginea și pornește containerul:

```powershell
docker build -t remote-desktop-server .
docker run -p 8080:8080 remote-desktop-server
```

Server-ul va asculta pe portul `8080`.

### 2. Rulare server local

```powershell
python server.py
```

### 3. Rulare client

```powershell
python client.py
```

### 4. Utilizare client

1. Introdu un nume unic de utilizator în câmpul `Nume utilizator`.
2. Apasă `Connect`.
3. Alege un utilizator din lista `Utilizatori conectati` și apasă `Selecteaza utilizator`.
4. Utilizatorul selectat primește o cerere și trebuie să aprobe partajarea ecranului.
5. Stream-ul începe numai după aprobare; utilizatorul poate refuza cererea și vede în status când își partajează ecranul.
6. Partajarea se oprește când vizitatorul apasă `Stop vizualizare` sau când utilizatorul care partajează apasă `Disconnect`.

## Ce acoperă aplicația

- conectare client la server cu nume unic
- refuz pentru nume duplicate și trimite motivul
- notificări `user_join` și `user_leave` pentru toți clienții
- trimiterea listei complete de utilizatori la conectare
- selecția unui target și primirea imaginii curente
- acord explicit de la utilizatorul a cărui captură de ecran este transmisă
- actualizări periodice de cadre la interval configurabil
- protocol binar robust cu header JSON + payload imagine
- limite pentru dimensiunea header-ului și payload-ului
- gestionare deconectări normale și neașteptate

## Teste

Rulează testele unitare din directorul proiectului:

```powershell
python -m unittest discover -s tests -v
```

## Configurare

Valorile implicite pot fi ajustate în `config.py` sau prin variabile de mediu:

- `RDS_SERVER_BIND_HOST` — host server
- `RDS_SERVER_CONNECT_HOST` — host client
- `RDS_SERVER_PORT` — port server
- `RDS_DEFAULT_INTERVAL_MS` — interval implicit de actualizare
- `RDS_SAVE_DIR` — director pentru capturile salvate local
- `MAX_USERNAME_LENGTH` — limita de 32 de caractere configurată în `config.py`
- Limitele protocolului pentru header și payload sunt configurate în `config.py` (64 KiB, respectiv 8 MiB).

## Siguranță și confidențialitate

- Aplicația cere acordul explicit al utilizatorului înainte să captureze și să transmită ecranul.
- Protocolul TCP nu oferă autentificare sau criptare. Folosește aplicația numai într-o rețea de încredere și nu expune portul serverului pe internet; nu este destinată utilizării în producție.
- Capturile primite sunt salvate local în `screenshots/`. Acest director este exclus din Git pentru a evita publicarea accidentală a conținutului de pe ecrane.
- Interfața client este implementată cu `tkinter`, capturarea cu `mss`, iar imaginile sunt transferate în format `PNG`.
- Stream-ul este suficient pentru urmărirea activității la distanță, chiar dacă nu este video în timp real.

## Pași pentru demonstrație

1. Pornește server-ul în Docker.
2. Conectează cel puțin doi clienți cu nume diferite.
3. Verifică lista de utilizatori și selectează un utilizator de pe primul client.
4. Confirmă cererea pe al doilea client și verifică afișarea cadrelor; repetă și refuzând cererea.
5. Mută o fereastră sau scrie într-un editor pentru a demonstra actualizările periodice.
6. Oprește vizualizarea sau deconectează un client și verifică actualizarea listei la ceilalți.
