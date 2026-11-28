# -*- coding: utf-8 -*-
"""Memory-mapped reader and CSV exporter for PSS/E OUTX files."""

from __future__ import print_function

import csv
import os
import struct
import sys

import numpy as np


_SIGNATURE = b"FuP_pHySPCD%"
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
    LABEL_BYTES = 32
    TITLE_BYTES = 120
    FIXED_HEADER_BYTES = 20
    MAX_CHANNELS = 1000000

    def __init__(self, path):
        self.path = path
        file_size = os.path.getsize(path)
        if file_size < self.FIXED_HEADER_BYTES:
            raise OutxFormatError("File is too small to be an OUTX file")

        with open(path, "rb") as stream:
            self.magic = stream.read(12)
            count_bytes = stream.read(4)
            version_bytes = stream.read(4)
            if len(count_bytes) != 4 or len(version_bytes) != 4:
                raise OutxFormatError("Truncated OUTX header")
            count_float = struct.unpack("<f", count_bytes)[0]
            self.format_version = struct.unpack("<f", version_bytes)[0]

            if self.magic != _SIGNATURE:
                raise OutxFormatError("Unrecognized OUTX signature: %r" % self.magic)
            if (not np.isfinite(count_float) or count_float != round(count_float)
                    or not (1 <= count_float <= self.MAX_CHANNELS)):
                raise OutxFormatError("Implausible channel count: %r" % count_float)
            self.n_channels = int(count_float)

            labels_bytes = stream.read(self.n_channels * self.LABEL_BYTES)
            if len(labels_bytes) != self.n_channels * self.LABEL_BYTES:
                raise OutxFormatError("Truncated channel-label block")
            self.labels = [
                labels_bytes[index:index + self.LABEL_BYTES]
                .decode("latin-1", "replace").strip(" \x00")
                for index in range(0, len(labels_bytes), self.LABEL_BYTES)
            ]
            title_bytes = stream.read(self.TITLE_BYTES)
            if len(title_bytes) != self.TITLE_BYTES:
                raise OutxFormatError("Truncated title block")
            self.title = title_bytes.decode("latin-1", "replace").strip(" \x00")

        self.data_offset = (self.FIXED_HEADER_BYTES
                            + self.n_channels * self.LABEL_BYTES
                            + self.TITLE_BYTES)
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
            with open(path, "rb") as stream:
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
            path, mode="r", dtype=self.record_dtype,
            offset=self.data_offset, shape=(self.n_steps,)
        )
        checked = self.records["count"][:min(16, self.n_steps)]
        if not np.all(checked == self.n_channels):
            raise OutxFormatError(
                "Record markers do not match channel count; unsupported OUTX variant"
            )
        self.csv_labels = _unique_names(self.labels)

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
