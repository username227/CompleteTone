#pragma once
// A candidate physical projection, NOT a finalized library schema.
namespace ct::sql {
inline constexpr auto schema=R"SQL(
CREATE TABLE root(id INTEGER PRIMARY KEY, location TEXT NOT NULL, accessible INTEGER NOT NULL CHECK(accessible IN(0,1)));
CREATE TABLE scan_run(id INTEGER PRIMARY KEY AUTOINCREMENT, root_id INTEGER NOT NULL REFERENCES root,
 state TEXT NOT NULL CHECK(state IN('running','interrupted','complete','failed')),
 visited INTEGER NOT NULL DEFAULT 0, parsed INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0,
 CHECK(visited=parsed+skipped));
CREATE TABLE track(id INTEGER PRIMARY KEY AUTOINCREMENT, root_id INTEGER NOT NULL REFERENCES root,
 locator TEXT NOT NULL, title TEXT NOT NULL, mtime INTEGER NOT NULL, size INTEGER NOT NULL,
 available INTEGER NOT NULL CHECK(available IN(0,1)), revision INTEGER NOT NULL DEFAULT 1,
 seen_run INTEGER REFERENCES scan_run, UNIQUE(root_id,locator));
CREATE TABLE field(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE tag(track_id INTEGER NOT NULL REFERENCES track ON DELETE CASCADE, field_id INTEGER NOT NULL REFERENCES field,
 ordinal INTEGER NOT NULL CHECK(ordinal>=0), raw TEXT NOT NULL, num INTEGER,
 PRIMARY KEY(track_id,field_id,ordinal)) WITHOUT ROWID;
CREATE TABLE artwork_ref(track_id INTEGER NOT NULL REFERENCES track ON DELETE CASCADE,
 label TEXT NOT NULL, PRIMARY KEY(track_id,label)) WITHOUT ROWID;
CREATE TABLE album_context(track_id INTEGER NOT NULL REFERENCES track ON DELETE CASCADE,
 slot INTEGER NOT NULL CHECK(slot>=1), name TEXT NOT NULL, album_artist TEXT, year INTEGER, disc INTEGER, number INTEGER, cover TEXT,
 PRIMARY KEY(track_id,slot), FOREIGN KEY(track_id,cover) REFERENCES artwork_ref(track_id,label)
 ) WITHOUT ROWID;
CREATE TABLE queue(id INTEGER PRIMARY KEY, current_position INTEGER NOT NULL, resume_ms INTEGER NOT NULL);
CREATE TABLE queue_item(queue_id INTEGER NOT NULL REFERENCES queue, position INTEGER NOT NULL,
 track_id INTEGER NOT NULL REFERENCES track, PRIMARY KEY(queue_id,position)) WITHOUT ROWID;
CREATE TABLE playlist(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE playlist_item(playlist_id INTEGER NOT NULL REFERENCES playlist, position INTEGER NOT NULL,
 track_id INTEGER NOT NULL REFERENCES track, PRIMARY KEY(playlist_id,position)) WITHOUT ROWID;
CREATE TABLE history(id INTEGER PRIMARY KEY, track_id INTEGER NOT NULL REFERENCES track, played_at INTEGER NOT NULL);
CREATE TABLE preference(track_id INTEGER PRIMARY KEY REFERENCES track, rating INTEGER NOT NULL);
CREATE TABLE redirect(retired INTEGER PRIMARY KEY, survivor INTEGER NOT NULL REFERENCES track, CHECK(retired!=survivor));
INSERT INTO root VALUES(1,'synthetic-local',1),(2,'synthetic-removable',1);
INSERT INTO field VALUES(1,'ARTIST'),(2,'GENRE'),(3,'PURCHASE_YEAR'),(4,'PLAYBACK_GROUP'),
 (5,'PLAYBACK_GROUP_ORDER'),(6,'ALBUM'),(7,'ALBUMARTIST'),(8,'YEAR'),(9,'CUSTOM_MULTI'),
 (10,'ALBUM_2_NAME'),(11,'ALBUM_2_COVER'),(12,'PRIVATE_CUSTOM'),
 (13,'ALBUM_2_ALBUMARTIST'),(14,'ALBUM_2_YEAR'),(15,'ALBUM_2_DISCNUMBER'),(16,'ALBUM_2_TRACK');
PRAGMA user_version=1;
)SQL";
inline constexpr auto indexes=R"SQL(
CREATE INDEX track_title ON track(title COLLATE NOCASE,id) WHERE available=1;
CREATE INDEX tag_raw_lookup ON tag(field_id,raw,track_id) WHERE raw<>'';
CREATE INDEX tag_num_lookup ON tag(field_id,num,track_id) WHERE num IS NOT NULL;
CREATE INDEX album_lookup ON album_context(name,album_artist,year,disc,number,track_id);
CREATE INDEX history_track ON history(track_id,played_at);
CREATE INDEX queue_track ON queue_item(track_id);
CREATE INDEX playlist_track ON playlist_item(track_id);
CREATE INDEX redirect_survivor ON redirect(survivor);
)SQL";
}
