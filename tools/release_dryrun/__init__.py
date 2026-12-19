"""Development dry run checks for the Windows installer and portable ZIP (task J, #15/#105).

Stdlib only. Reads what ``build.ps1`` produced in an isolated checkout and writes a value-free
report (relative names, sizes, digests, fixed finding codes). It never uploads, signs, installs
or publishes anything, and a missing or unreadable input is a finding, never a pass.
"""
