import { spawnSync } from "node:child_process";
import {fileURLToPath} from 'node:url';
const entry = fileURLToPath(new URL('./relay.py',import.meta.url));
const worker=spawnSync('/usr/bin/python3',['-B',entry],{stdio:'inherit'});
process.exit(worker.status??1);
