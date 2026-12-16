#!/usr/bin/env python3
##===----------------------------------------------------------------------===##
## Copyright © 2026 container-compose project authors.
##
## Licensed under the Apache License, Version 2.0 (the "License");
## you may not use this file except in compliance with the License.
## You may obtain a copy of the License at
##
##   https://www.apache.org/licenses/LICENSE-2.0
##
## Unless required by applicable law or agreed to in writing, software
## distributed under the License is distributed on an "AS IS" BASIS,
## WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
## See the License for the specific language governing permissions and
## limitations under the License.
##===----------------------------------------------------------------------===##

# Copyright 2026 container-compose project authors. SPDX-License-Identifier: Apache-2.0
"""Substitute only the actual frozen runtime-notices asset digest."""
import argparse
import hashlib
import os
from pathlib import Path
import re

TEMPLATE_SHA256='64c87142500fb04a395b33eccb872e6b92e80bd0b0c664ad209792835f5e6d80'
PLACEHOLDER='@RUNTIME_NOTICES_SHA256@'

def render(data, notices_sha256):
    if hashlib.sha256(data).hexdigest()!=TEMPLATE_SHA256:
        raise ValueError('Frozen formula template differs')
    if not re.fullmatch(r'[0-9a-f]{64}',notices_sha256) or notices_sha256=='0'*64:
        raise ValueError('Actual non-placeholder notices digest is required')
    text=data.decode('utf-8')
    if text.count(PLACEHOLDER)!=1:
        raise ValueError('Exactly one notices placeholder is required')
    return text.replace(PLACEHOLDER,notices_sha256).encode('utf-8')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notices-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    template=Path(__file__).with_name('container-bazel.rb.in')
    if template.is_symlink():raise ValueError('Template is aliased')
    data=render(template.read_bytes(),args.notices_sha256)
    output=args.output
    if not output.is_absolute() or output.parent.resolve()!=output.parent or output.parent.stat().st_uid!=os.getuid():
        raise ValueError('Output parent is not canonical and owned')
    fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())
    print(hashlib.sha256(data).hexdigest())

if __name__=='__main__':main()
