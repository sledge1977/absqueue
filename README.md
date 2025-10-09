# AbsQueue - AudioBookShelf Podcast Queue Manager

A Python script for automatically syncing unfinished podcast episodes to a playlist in AudioBookShelf.

## Features

- **Automatic Adding**: Adds new, unfinished podcast episodes to the playlist
- **Smart Sorting**: Episodes are sorted by publication date
- **Playlist Management**: Automatically creates a playlist if it doesn't exist
- **Progress Tracking**: Checks listening status via AudioBookShelf API
- **Remove Finished Episodes**: New option to remove already listened episodes
- **Detailed Logging**: Comprehensive logging of all actions

## Installation

1. Clone or download the repository
2. Install dependencies:
   ```bash
   pip install requests
   ```

## Configuration

1. Copy `config.json.example` to `config.json`
2. Edit the configuration file:

```json
{
  "base_url": "http://your-audiobookshelf-url:port",
  "token": "your-api-token",
  "library_name": "Podcasts",
  "playlist_name": "Podcast Queue",
  "auto_add": true
}
```

### Configuration Options

- `base_url`: URL to your AudioBookShelf instance
- `token`: API token from AudioBookShelf settings
- `library_name`: Name of the podcast library (default: "Podcasts")
- `playlist_name`: Name of the playlist to manage (default: "Podcast")
- `auto_add`: Automatic adding of new episodes (true/false)

## Usage

### Basic Synchronization
```bash
python absqueue.py --config config.json
```

### With Removal of Finished Episodes
```bash
python absqueue.py --config config.json --remove-finished
```

### Available Options

- `--config`: Path to JSON configuration file (required)
- `--remove-finished`: Removes finished episodes from the playlist

## How It Works

1. **Load Library**: Loads all podcasts from the specified library
2. **Find/Create Playlist**: Searches for the playlist or creates it if needed
3. **Analyze Episodes**: Checks progress of all podcast episodes
4. **Add New Episodes**: Adds unfinished episodes to the playlist (when `auto_add: true`)
5. **Remove Finished**: Removes listened episodes (when `--remove-finished` is used)

## Logging

The script creates a log file (`podcast_sync.log`) in the same directory as the configuration file. All actions are logged both to the file and to the console.

## API Compatibility

Developed for AudioBookShelf API v2. The script uses the following endpoints:
- `/api/libraries` - List libraries
- `/api/libraries/{id}/items` - Load podcast items
- `/api/playlists` - Playlist management
- `/api/me/progress/{itemId}/{episodeId}` - Progress tracking

## Development

This project was developed with assistance from AI tools, specifically GitHub Copilot, for code generation, documentation, and optimization. The core functionality, architecture decisions, and requirements were human-driven, while AI assistance was used for:

- Code implementation and structure
- Documentation and comments
- Error handling patterns
- API integration best practices
- Code optimization and refactoring

## Contributing

Contributions are welcome! Please feel free to submit issues, feature requests, or pull requests.

## License

This project is licensed under the MIT License.