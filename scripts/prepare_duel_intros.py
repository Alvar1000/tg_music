#!/usr/bin/env python3
"""Пакетная подготовка 15-секундных интро без изменения исходных MP3."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def norm(value):
    value = unicodedata.normalize('NFKD', value.casefold())
    return ''.join(c for c in value if c.isalnum() and not unicodedata.combining(c))


def probe(path):
    result = subprocess.run([
        'ffprobe', '-v', 'error', '-show_entries',
        'format=duration:format_tags=artist,title', '-of', 'json', str(path),
    ], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)['format']


def metadata(path):
    data = probe(path)
    tags = {k.casefold(): v.strip() for k, v in data.get('tags', {}).items()}
    fallback = re.split(r'\s+[-–—]\s+', path.stem, maxsplit=1)
    artist = tags.get('artist') or (fallback[0].strip() if len(fallback) == 2 else '')
    title = tags.get('title') or (fallback[1].strip() if len(fallback) == 2 else '')
    if not artist or not title:
        raise ValueError('нужны теги artist/title или имя «Группа - Песня.mp3»')
    if float(data['duration']) < 15:
        raise ValueError('исходник короче 15 секунд')
    return artist, title


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     suffix='.tmp', delete=False) as stream:
        temp = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    temp.replace(path)


def artist_index():
    data = json.loads((ROOT / 'content/duel_dictionary.json').read_text())
    result = {}
    for artist in data['artists'] + data['people']:
        for name in [artist['name'], *artist.get('aliases', [])]:
            key = norm(name)
            if key in result and result[key]['key'] != artist['key']:
                raise ValueError(f'неоднозначное имя артиста в справочнике: {name}')
            result[key] = artist
    return result


def cut(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        output = Path(temp) / 'intro.mp3'
        # Убираем только начальную тишину; в конце фрагмента — короткое затухание.
        subprocess.run([
            'ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-i', str(source), '-map', '0:a:0', '-vn', '-map_metadata', '-1',
            '-af', 'silenceremove=start_periods=1:start_duration=0.01:'
            'start_threshold=-50dB,atrim=duration=15,afade=t=out:st=14.3:d=0.7',
            '-ar', '44100', '-ac', '2', '-c:a', 'libmp3lame',
            '-b:a', '128k', str(output),
        ], check=True, capture_output=True, text=True)
        duration = float(probe(output)['duration'])
        if not 14.95 <= duration <= 15.15:
            raise ValueError(f'после удаления тишины получилось {duration:.2f} с вместо 15')
        output.replace(destination)
    return duration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='MP3 или папка с MP3, включая подпапки')
    parser.add_argument('--catalog', type=Path, default=ROOT / 'content/duel_intros.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'content/duel_intros')
    args = parser.parse_args()
    for executable in ('ffmpeg', 'ffprobe'):
        if not shutil.which(executable):
            parser.error(f'не найдена команда {executable}')
    source = args.source.expanduser().resolve()
    output = args.output.resolve()
    catalog_path = args.catalog.resolve()
    if not output.is_relative_to(ROOT) or not catalog_path.is_relative_to(ROOT):
        parser.error('результаты должны оставаться внутри tg_music')
    if source.is_dir():
        files = sorted(p.resolve() for p in source.rglob('*')
                       if p.is_file() and p.suffix.casefold() == '.mp3'
                       and not p.resolve().is_relative_to(output))
    elif source.is_file() and source.suffix.casefold() == '.mp3':
        files = [source]
    else:
        parser.error('укажи существующий MP3 или папку')
    if not files:
        parser.error('MP3 не найдены (папка результата не импортируется повторно)')
    index = artist_index()
    data = json.loads(catalog_path.read_text()) if catalog_path.exists() else {
        'note': 'Интро по 15 секунд. Новые записи включать после проверки фрагмента и названия.',
        'tracks': [],
    }
    by_id = {t['id']: t for t in data['tracks']}
    by_hash = {t['source']['sha256']: t for t in data['tracks'] if t.get('source', {}).get('sha256')}
    if len(by_id) != len(data['tracks']):
        parser.error('в каталоге повторяются ID треков')
    failures = 0
    for file in files:
        try:
            artist, title = metadata(file)
            match = index.get(norm(artist)) or index.get(norm(artist.split(', ', 1)[0]))
            artist_key = match['key'] if match else None
            identity = (artist_key or norm(artist)) + ':' + norm(title)
            track_id = 'intro_' + hashlib.sha256(identity.encode()).hexdigest()[:16]
            checksum = digest(file)
            old = by_hash.get(checksum) or by_id.get(track_id)
            if old:
                if old.get('source', {}).get('sha256') == checksum:
                    if not (output / old['file']).is_file():
                        raise ValueError('фрагмент из каталога отсутствует; восстанови его перед импортом')
                    print(f'Уже есть: {artist} — {title}')
                else:
                    print(f'Пропуск другой версии существующей песни: {artist} — {title}')
                continue
            filename = f'{track_id}_{checksum[:10]}.mp3'
            duration = cut(file, output / filename)
            track = dict(
                id=track_id, artist_key=artist_key,
                artist=artist, title=title,
                file=filename, duration=round(duration, 3), enabled=False,
                review_status='needs_review',
                source=dict(kind='owner_file', filename=file.name,
                            sha256=checksum, url=None, usage=None),
            )
            data['tracks'].append(track)
            by_id[track_id] = track
            by_hash[checksum] = track
            # Сохраняем после каждого трека: прерывание не теряет готовую часть пакета.
            write_json(catalog_path, data)
            print(f'Готово: {track["artist"]} — {title} → {filename}')
            if not artist_key:
                print('  Артист не найден в справочнике: требуется сопоставить artist_key.')
        except (ValueError, KeyError, subprocess.CalledProcessError, OSError) as exc:
            failures += 1
            detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
            print(f'Ошибка: {file.name}: {detail}', file=sys.stderr)
    write_json(catalog_path, data)
    print(f'В каталоге: {len(data["tracks"])}. Ошибок в пакете: {failures}.')
    print('Новые треки отключены до проверки исполнителя и названия песни.')
    return int(failures > 0)


if __name__ == '__main__':
    raise SystemExit(main())
