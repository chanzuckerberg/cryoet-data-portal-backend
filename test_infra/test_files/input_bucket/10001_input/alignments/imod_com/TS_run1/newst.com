$newstack -StandardInput
InputFile	TS_run1.st
OutputFile	TS_run1.ali
TransformFile	TS_run1.xf
TaperAtFill     1,0
AdjustOrigin
OffsetsInXandY  0.0,0.0
ImagesAreBinned 1.0
BinByFactor     1
$if (-e ./savework) ./savework
