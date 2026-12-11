"""Add Belle to the pinned Voice Support grammar and build its four graphs."""

import argparse
import asyncio
import tarfile
from pathlib import Path

import yaml
from voice.kaldi import SpeechTools, load_config, prepare_model, train_wake_word


async def build(archive):
    path = Path("wake.yaml")
    settings = yaml.safe_load(path.read_text())
    belle = yaml.safe_load(Path(__file__).with_name("hey_belle.yaml").read_text())
    settings["wake_words"].update(belle)
    path.write_text(yaml.safe_dump(settings, sort_keys=False, allow_unicode=True))
    config = load_config(path)
    word = config.wake_words["hey_belle"]
    model = prepare_model(word.model, config.models[word.model].directory, config.train_dir)
    directory = await train_wake_word(word, model, config.train_dir, SpeechTools.from_dir(config.tools_dir))
    files = ["manifest.json"]
    files.extend(f"graph_{tag}/HCLG.fst" for tag in ("kw", "bg", "prefix", "kwc"))
    for tag in ("kw", "kwc"):
        files.extend([f"graph_{tag}/words.txt", f"data/lang_{tag}/phones/word_boundary.int"])
    for name in files:
        if (directory / name).stat().st_size == 0:
            raise ValueError(f"Empty decoder input: {name}")
    if archive:
        with tarfile.open(archive, "w:xz") as bundle:
            for name in sorted(files):
                info = tarfile.TarInfo(name)
                info.size = (directory / name).stat().st_size
                with (directory / name).open("rb") as source:
                    bundle.addfile(info, source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Pack portable decoder files for a release")
    asyncio.run(build(parser.parse_args().archive))
