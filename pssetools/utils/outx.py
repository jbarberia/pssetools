# -*- coding: utf-8 -*-
"""Memory-mapped reader and CSV exporter for PSS/E OUTX files."""

from __future__ import print_function

import csv
import os
import struct
import sys

import numpy as np


_SIGNATURE = b"FuP_pHySPCD%"
_SFL_TAG = b"PTI_SFL_"
_PRINTABLE = bytes(bytearray(range(32, 127))) + b"\x00"
_text_type = type(u"")


class OutxFormatError(ValueError):
    pass


def _unique_names(labels):
    used = set(["time"])
    counts = {}
    result = []
    for index, label in enumerate(labels, 1):
        base = label or "channel_%d" % index
        count = counts.get(base, 1)
        candidate = base
        while candidate in used:
            count += 1
            candidate = "%s__%d" % (base, count)
        counts[base] = count
        used.add(candidate)
        result.append(candidate)
    return result


def _open_csv(path):
    if sys.version_info[0] == 2:
        return open(path, "wb")
    return open(path, "w", newline="")


def _csv_text(value):
    if sys.version_info[0] == 2 and isinstance(value, _text_type):
        return value.encode("utf-8")
    return value


class FastOutx(object):
    """Lector memory-mapped de OUTX de PSS/E.

    Variantes soportadas (se detectan solas):
      * "legacy": firma + [n_canales float32][2.0] + etiquetas + titulo + registros.
      * "sfl":    firma + "PTI_SFL_" + cabecera con tablas de indices, y mas adelante
                  el mismo bloque [n_canales][1.0] + etiquetas, y los mismos registros.
    En ambas los registros son [n_canales, tiempo, valores...] float32 little-endian,
    con un cierre opcional de 8 bytes (0.0, -9999.0).
    """

    LABEL_BYTES = 32
    TITLE_BYTES = 120
    FIXED_HEADER_BYTES = 20
    MAX_CHANNELS = 1000000
    SFL_HEADER_SCAN = 4 * 1024 * 1024   # bytes de cabecera donde se busca el bloque de etiquetas
    SFL_TITLE_BYTES = 96
    SCAN_CHUNK_WORDS = 1 << 20

    def __init__(self, path):
        self.path = path
        file_size = os.path.getsize(path)
        if file_size < self.FIXED_HEADER_BYTES:
            raise OutxFormatError("File is too small to be an OUTX file")

        with open(path, "rb") as stream:
            self.magic = stream.read(12)
            tag = stream.read(8)
        if len(tag) != 8:
            raise OutxFormatError("Truncated OUTX header")
        if self.magic != _SIGNATURE:
            raise OutxFormatError("Unrecognized OUTX signature: %r" % self.magic)

        if tag == _SFL_TAG:
            self.variant = "sfl"
            self._read_sfl_header(file_size)
        else:
            self.variant = "legacy"
            self._read_legacy_header(file_size, tag)

        self._map_records(file_size)
        self.csv_labels = _unique_names(self.labels)

    # ------------------------------------------------------------------ cabeceras
    def _check_count(self, count_float):
        if (not np.isfinite(count_float) or count_float != round(count_float)
                or not (1 <= count_float <= self.MAX_CHANNELS)):
            raise OutxFormatError("Implausible channel count: %r" % count_float)
        return int(count_float)

    def _decode_labels(self, blob):
        return [
            blob[index:index + self.LABEL_BYTES]
            .decode("latin-1", "replace").strip(" \x00")
            for index in range(0, len(blob), self.LABEL_BYTES)
        ]

    def _read_legacy_header(self, file_size, tag):
        count_float = struct.unpack("<f", tag[:4])[0]
        self.format_version = struct.unpack("<f", tag[4:8])[0]
        self.n_channels = self._check_count(count_float)
        with open(self.path, "rb") as stream:
            stream.seek(self.FIXED_HEADER_BYTES)
            labels_bytes = stream.read(self.n_channels * self.LABEL_BYTES)
            if len(labels_bytes) != self.n_channels * self.LABEL_BYTES:
                raise OutxFormatError("Truncated channel-label block")
            self.labels = self._decode_labels(labels_bytes)
            title_bytes = stream.read(self.TITLE_BYTES)
            if len(title_bytes) != self.TITLE_BYTES:
                raise OutxFormatError("Truncated title block")
            self.title = title_bytes.decode("latin-1", "replace").strip(" \x00")
        self.data_offset = (self.FIXED_HEADER_BYTES
                            + self.n_channels * self.LABEL_BYTES
                            + self.TITLE_BYTES)

    def _read_sfl_header(self, file_size):
        with open(self.path, "rb") as stream:
            stream.seek(20)
            self.format_version = struct.unpack("<i", stream.read(4))[0]
            stream.seek(0)
            head = stream.read(min(file_size, self.SFL_HEADER_SCAN))
        words = np.frombuffer(head[:len(head) // 4 * 4], dtype="<f4")
        if len(words) < 8:
            raise OutxFormatError("Truncated SFL header")
        cur, nxt = words[:-1], words[1:]
        with np.errstate(invalid="ignore"):
            mask = ((cur >= 1) & (cur <= self.MAX_CHANNELS) & (cur == np.floor(cur))
                    & ((nxt == 1.0) | (nxt == 2.0)))
        mask[:5] = False  # dentro de la firma/tag
        found = None
        with open(self.path, "rb") as stream:
            for index in np.flatnonzero(mask):
                count = int(cur[index])
                label_start = 4 * (int(index) + 2)
                stream.seek(label_start)
                blob = stream.read(count * self.LABEL_BYTES)
                if len(blob) != count * self.LABEL_BYTES:
                    continue
                # todas las etiquetas deben ser texto imprimible
                if blob.translate(None, _PRINTABLE):
                    continue
                title = stream.read(self.SFL_TITLE_BYTES)
                found = (count, label_start, blob, title)
                break
        if found is None:
            raise OutxFormatError("Channel-label block not found in SFL header")
        self.n_channels, self.labels_offset, blob, title = found
        self.labels = self._decode_labels(blob)
        self.title = title.decode("latin-1", "replace").strip(" \x00")
        labels_end = self.labels_offset + self.n_channels * self.LABEL_BYTES
        self.data_offset = self._find_sfl_data_offset(labels_end, file_size)

    def _find_sfl_data_offset(self, start, file_size):
        """Primer registro: marcador float32(n) que se repite cada record_bytes."""
        n = self.n_channels
        record_words = n + 2
        record_bytes = record_words * 4
        total_words = file_size // 4
        words = np.memmap(self.path, mode="r", dtype="<f4", shape=(total_words,))
        marker = np.float32(n)
        first = start // 4
        found = None
        for base in range(first, total_words, self.SCAN_CHUNK_WORDS):
            segment = words[base:min(base + self.SCAN_CHUNK_WORDS, total_words)]
            for hit in np.flatnonzero(segment == marker):
                word = base + int(hit)
                payload = file_size - 4 * word
                if payload < record_bytes or payload % record_bytes not in (0, 8):
                    continue
                n_rec = payload // record_bytes
                probes = sorted(set([0, min(1, n_rec - 1), min(2, n_rec - 1), n_rec - 1]))
                valid = True
                for k in probes:
                    position = word + k * record_words
                    if words[position] != marker or not np.isfinite(words[position + 1]):
                        valid = False
                        break
                if valid:
                    found = 4 * word
                    break
            if found is not None:
                break
        words = None  # libera el memmap
        if found is None:
            raise OutxFormatError("Could not locate the first data record in SFL file")
        return found

    def _map_records(self, file_size):
        self.record_dtype = np.dtype([
            ("count", "<f4"),
            ("time", "<f4"),
            ("values", "<f4", (self.n_channels,)),
        ])
        payload = file_size - self.data_offset
        if payload < 0:
            raise OutxFormatError("Data offset is beyond end of file")
        remainder = payload % self.record_dtype.itemsize
        self.trailer_bytes = 0
        if remainder == 8:
            with open(self.path, "rb") as stream:
                stream.seek(file_size - 8)
                trailer = stream.read(8)
            if struct.unpack("<ff", trailer) != (0.0, -9999.0):
                raise OutxFormatError("Invalid 8-byte OUTX end marker")
            self.trailer_bytes = 8
            payload -= 8
        elif remainder:
            raise OutxFormatError(
                "Unsupported trailing block of %d bytes" % remainder
            )

        self.n_steps = payload // self.record_dtype.itemsize
        if not self.n_steps:
            raise OutxFormatError("No samples found after the file header")
        self.records = np.memmap(
            self.path, mode="r", dtype=self.record_dtype,
            offset=self.data_offset, shape=(self.n_steps,)
        )
        checked = self.records["count"][:min(16, self.n_steps)]
        if not np.all(checked == self.n_channels):
            raise OutxFormatError(
                "Record markers do not match channel count; unsupported OUTX variant"
            )

    @property
    def time(self):
        return self.records["time"]

    @property
    def values(self):
        return self.records["values"]

    def export_csv(self, output, channels=None, chunk=2000):
        """Export all or selected one-based channels in bounded chunks."""
        if chunk <= 0:
            raise ValueError("chunk must be greater than zero")
        if channels is None:
            channels = list(range(1, self.n_channels + 1))
        else:
            channels = list(channels)
            if not channels:
                channels = list(range(1, self.n_channels + 1))
        if any(not 1 <= channel <= self.n_channels for channel in channels):
            raise IndexError("Channel numbers must be 1..%d" % self.n_channels)

        indices = np.asarray(channels, dtype=np.intp) - 1
        header = ["time"] + [self.csv_labels[index] for index in indices]
        with _open_csv(output) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow([_csv_text(value) for value in header])
            for start in range(0, self.n_steps, chunk):
                stop = min(start + chunk, self.n_steps)
                block = np.column_stack((
                    self.time[start:stop],
                    self.values[start:stop, indices],
                ))
                np.savetxt(stream, block, delimiter=",", fmt="%.9g")


def convert_outx_to_csv(outx_path, csv_path=None):
    """Convert an OUTX file to a CSV beside it unless an output is supplied."""
    if csv_path is None:
        csv_path = os.path.splitext(outx_path)[0] + ".csv"
    FastOutx(outx_path).export_csv(csv_path)
    return csv_path
