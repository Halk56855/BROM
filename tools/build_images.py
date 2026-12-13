def compute_ext4_size(source: Path) -> int:
    total_bytes = 0
    dir_count = 1
    file_count = 0

    for root, dirs, files in os.walk(source, followlinks=False):
        root_path = Path(root)
        for d in dirs:
            p = root_path / d
            if not p.is_symlink():
                dir_count += 1
        for f in files:
            p = root_path / f
            file_count += 1
            if p.is_symlink():
                total_bytes += BLOCK_SIZE
            else:
                try:
                    sz = p.lstat().st_size
                except OSError:
                    sz = 0
                aligned = ((sz + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE
                total_bytes += max(aligned, BLOCK_SIZE)

    # هامش مضبوط للـ metadata والـ journal والـ lost+found ضمن حد مجموعة super
    inode_overhead = (dir_count + file_count + 128) * 256
    raw_target = int((total_bytes + inode_overhead) * 1.04) + (6 * 1024 * 1024)
    min_size = 16 * 1024 * 1024
    size = max(raw_target, min_size)
    return ((size + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE
