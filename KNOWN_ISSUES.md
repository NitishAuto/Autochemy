# AutoChemy 1.0: known problems

AutoChemy 1.0 is kept so that people who already use it can still get it. The program is unchanged, so the problems
below are still in it. They are fixed in [AutoChemy 2.0](https://github.com/NitishAuto/Autochemy).

## 1. Scratch job scripts can move files that are not part of your job

This concerns the job scripts for ORCA that work in a scratch folder, for clusters (PBS and SLURM) and for a Linux workstation.
If the scratch folder cannot be created, for example because the scratch path is wrong or the disk is full, the script does
not stop. Its last step then moves files from the top of the disk (`/`) into your job folder, as far as your
account is allowed to.

**If you use 1.0:** before you submit such a script, find the line that starts with `tdir=$(mktemp -d` and add this line
directly below it:

```bash
if [ -z "$tdir" ] || [ ! -d "$tdir" ]; then echo "No scratch folder, stopping." >&2; exit 1; fi
```

Scripts that you made earlier with 1.0 need the same line.

## 2. The Methods text can be wrong

The Methods text and the AI writing prompts in the Orbitals module can name a functional, basis set or solvent that your
calculation did not use, because they describe the settings chosen in the window and not the ORCA output.

**If you use 1.0:** do not copy this text into a paper or thesis without checking every setting against your ORCA input and
output. If you already used it, please check it again.

## 3. Some pasted Gaussian geometries are read wrongly

If the atom lines have a freeze code after the element (such as `O -1 0.0 0.0 0.1`), 1.0 takes the freeze code as the x
coordinate and the atoms end up in the wrong place. Gaussian inputs with coordinates in bohr (`units=au`) are read as angstrom.

**If you use 1.0:** convert such inputs to XYZ in angstrom first, and look at the structure before you run the job.

## 4. A file name can put a command into a job script

1.0 writes the job name into the script as it is. A name that contains shell code, for example from a file somebody sent you,
would run as a command when the job starts.

**If you use 1.0:** use only letters, digits, `-`, `_` and `.` in job and file names, and read each script before you submit it.

This list has the problems we consider most important. It is not complete.
