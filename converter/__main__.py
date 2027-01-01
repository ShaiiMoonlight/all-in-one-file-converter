"""Starts the program. Kept light, because Explorer starts it once per file."""
import os
import sys

# A Windows program without a console has nowhere to print.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

if __name__ == "__main__":
    if sys.argv[1:2] == ["--pdf-to-docx"]:
        from converter.engines.documents import pdf_to_docx
        pdf_to_docx(*sys.argv[2:4])
    elif sys.argv[1:2] == ["--pdf-save"]:
        from converter.engines.pdf import main
        main(sys.argv[2])
    elif sys.argv[1:2] == ["--fetch"]:
        from converter.fetch import main
        main(sys.argv[2])
    else:
        from converter.launch import main
        main(sys.argv[1:])
