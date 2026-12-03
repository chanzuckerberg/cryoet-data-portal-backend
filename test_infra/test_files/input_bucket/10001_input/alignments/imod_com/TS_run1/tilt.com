$tilt -StandardInput
InputProjections TS_run1.st
OutputFile TS_run1.rec
IMAGEBINNED 1
TILTFILE TS_run1.tlt
THICKNESS 100
RADIAL 0.35 0.035
FalloffIsTrueSigma 1
XAXISTILT 0.0
SCALE 0.0 250.0
PERPENDICULAR
Mode 2
FULLIMAGE 6 8
SUBSETSTART 0 0
AdjustOrigin
XTILTFILE TS_run1.xtilt
OFFSET 0.0
SHIFT 0.0 0.0
EXCLUDELIST 2
$if (-e ./savework) ./savework
