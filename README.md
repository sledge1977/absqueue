# AbsQueue - AudioBookShelf Podcast Queue Manager

Ein Python-Script zur automatischen Synchronisation von unabgeschlossenen Podcast-Episoden mit einer Playlist in AudioBookShelf.

## Features

- **Automatisches Hinzufügen**: Fügt neue, unabgeschlossene Podcast-Episoden zur Playlist hinzu
- **Intelligente Sortierung**: Episoden werden nach Veröffentlichungsdatum sortiert
- **Playlist-Management**: Erstellt automatisch eine Playlist, falls sie nicht existiert
- **Fortschritts-Tracking**: Prüft den Hörstatus über die AudioBookShelf API
- **Abgeschlossene Episoden entfernen**: Neue Option zum Entfernen bereits gehörter Episoden
- **Detailliertes Logging**: Ausführliche Protokollierung aller Aktionen

## Installation

1. Repository klonen oder herunterladen
2. Abhängigkeiten installieren:
   ```bash
   pip install requests
   ```

## Konfiguration

1. Kopiere `config.json.example` zu `config.json`
2. Bearbeite die Konfigurationsdatei:

```json
{
  "base_url": "http://deine-audiobookshelf-url:port",
  "token": "dein-api-token",
  "library_name": "Podcasts",
  "playlist_name": "Podcast Queue",
  "auto_add": true
}
```

### Konfigurationsoptionen

- `base_url`: URL zu deiner AudioBookShelf-Instanz
- `token`: API-Token aus den AudioBookShelf-Einstellungen
- `library_name`: Name der Podcast-Bibliothek (Standard: "Podcasts")
- `playlist_name`: Name der zu verwaltenden Playlist (Standard: "Podcast")
- `auto_add`: Automatisches Hinzufügen neuer Episoden (true/false)

## Verwendung

### Grundlegende Synchronisation
```bash
python absqueue.py --config config.json
```

### Mit Entfernung abgeschlossener Episoden
```bash
python absqueue.py --config config.json --remove-finished
```

### Verfügbare Optionen

- `--config`: Pfad zur JSON-Konfigurationsdatei (erforderlich)
- `--remove-finished`: Entfernt abgeschlossene Episoden aus der Playlist

## Funktionsweise

1. **Bibliothek laden**: Lädt alle Podcasts aus der angegebenen Bibliothek
2. **Playlist finden/erstellen**: Sucht nach der Playlist oder erstellt sie bei Bedarf
3. **Episoden analysieren**: Prüft den Fortschritt aller Podcast-Episoden
4. **Neue Episoden hinzufügen**: Fügt unabgeschlossene Episoden zur Playlist hinzu (wenn `auto_add: true`)
5. **Abgeschlossene entfernen**: Entfernt gehörte Episoden (wenn `--remove-finished` verwendet wird)

## Logging

Das Script erstellt eine Logdatei (`podcast_sync.log`) im gleichen Verzeichnis wie die Konfigurationsdatei. Alle Aktionen werden sowohl in die Datei als auch auf die Konsole ausgegeben.

## API-Kompatibilität

Entwickelt für AudioBookShelf API v2. Das Script nutzt folgende Endpunkte:
- `/api/libraries` - Bibliotheken auflisten
- `/api/libraries/{id}/items` - Podcast-Items laden
- `/api/playlists` - Playlist-Management
- `/api/me/progress/{itemId}/{episodeId}` - Fortschritts-Tracking

## Lizenz

Dieses Projekt steht unter der MIT-Lizenz.