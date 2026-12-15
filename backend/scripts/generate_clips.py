"""권한이 있는 영상 파일에서 검수된 장면의 클립과 대표 이미지를 만듭니다(FFmpeg 필요).

    .venv\\Scripts\\python.exe backend\\scripts\\generate_clips.py
    설치: winget install --id Gyan.FFmpeg -e   (설치 뒤 터미널을 새로 엽니다)

YouTube 영상은 내려받지 않으며 이 스크립트의 대상이 아닙니다. CSV의 '영상권한'이 비어 있는 파일도 만들지 않습니다.
영상 파일은 content_db/raw 아래에 두고, CSV의 '영상파일'에 그 폴더 기준 경로를 적습니다.
"""
import argparse
import shutil
import subprocess

from content_cli import Settings
from app.content_repository import ContentRepository, write_json


def clip_command(ffmpeg: str, source, target, start: float, length: float) -> list[str]:
    return [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{start:g}", "-i", str(source), "-t", f"{length:g}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(target)]


def frame_command(ffmpeg: str, source, target, at: float) -> list[str]:
    return [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{at:g}", "-i", str(source), "-frames:v", "1", "-q:v", "3", str(target)]


def generate(repository: ContentRepository, ffmpeg: str) -> tuple[int, list[str]]:
    index, made, skipped = repository.index, 0, []
    raw = (repository.root / "raw").resolve()
    for video in index.videos if index else []:
        if video.source_type != "file":
            continue
        source = (raw / (video.file_path or "")).resolve()
        if not video.rights:
            skipped.append(f"{video.video_id}: 영상권한이 비어 있음")
            continue
        if raw not in source.parents or not source.is_file():
            skipped.append(f"{video.video_id}: content_db/raw에 영상 파일이 없음")
            continue
        by_id = {scene.scene_id: scene for scene in index.scenes}
        for row in repository.scenes(video.video_id):
            if row["status"] != "verified":
                continue
            clip, image = f"{row['scene_id']}.mp4", f"{row['scene_id']}.jpg"
            try:
                for folder in ("clips", "thumbnails"):
                    (repository.root / folder).mkdir(parents=True, exist_ok=True)
                subprocess.run(clip_command(ffmpeg, source, repository.root / "clips" / clip, row["start_sec"], row["duration_sec"]), check=True)
                subprocess.run(frame_command(ffmpeg, source, repository.root / "thumbnails" / image, row["thumbnail_sec"]), check=True)
            except (OSError, subprocess.CalledProcessError) as exc:
                skipped.append(f"{row['scene_id']}: FFmpeg 실패({type(exc).__name__})")
                continue
            by_id[row["scene_id"]].clip_path, by_id[row["scene_id"]].thumbnail_path = clip, image
            made += 1
    if made:
        write_json(repository.index_path, index.model_dump())
    return made, skipped


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg", help="ffmpeg 실행 파일 경로(PATH에 없을 때)")
    path = parser.parse_args().ffmpeg or shutil.which("ffmpeg")
    if not path:
        print("FFmpeg가 없습니다. 'winget install --id Gyan.FFmpeg -e'로 설치한 뒤 터미널을 새로 열어 주세요.")
        raise SystemExit(1)
    count, problems = generate(ContentRepository(Settings()), path)
    for problem in problems:
        print("건너뜀", problem)
    print(f"클립과 대표 이미지 {count}쌍을 만들었습니다.")
    raise SystemExit(0)
