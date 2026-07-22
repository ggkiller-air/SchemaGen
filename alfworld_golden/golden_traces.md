# ALFWorld golden reference traces (dataset expert plans)

OPT-IN attachment for schema generation. Each example: a human goal annotation +
the dataset's expert high-level plan, rendered category-level (the live agent must
still ground categories to concrete '<name> <N>' ids and search for locations —
the expert knew the object positions; the agent does not).

Trials used (check eval overlap before reporting):
- pick_and_place_simple-Book-None-SideTable-329/trial_T20190908_050633_745514
- pick_and_place_simple-Book-None-Sofa-229/trial_T20190907_042856_259139
- look_at_obj_in_light-AlarmClock-None-DeskLamp-323/trial_T20190909_044715_250790
- look_at_obj_in_light-Bowl-None-DeskLamp-301/trial_T20190909_150719_492274
- pick_clean_then_place_in_recep-AppleSliced-None-DiningTable-27/trial_T20190907_151802_277016
- pick_clean_then_place_in_recep-ButterKnife-None-CounterTop-8/trial_T20190909_105559_983897
- pick_cool_then_place_in_recep-Apple-None-CounterTop-14/trial_T20190909_044933_815840
- pick_cool_then_place_in_recep-Apple-None-GarbageCan-2/trial_T20190906_195943_081289
- pick_heat_then_place_in_recep-Apple-None-DiningTable-26/trial_T20190907_060234_011675
- pick_heat_then_place_in_recep-Apple-None-SinkBasin-25/trial_T20190909_103008_353204
- pick_two_obj_and_place-AlarmClock-None-Dresser-305/trial_T20190907_165826_194855
- pick_two_obj_and_place-Book-None-Desk-302/trial_T20190906_181233_363875

## pick_and_place_simple

### example 1: move a magazine from the bed to the table
1. go to bed
2. take book (from the receptacle found at the current location)
3. go to sidetable
4. move book to sidetable

### example 2: Move a book from a desk to a sofa.
1. go to sidetable
2. take book (from the receptacle found at the current location)
3. go to sofa
4. move book to sofa

## look_at_obj_in_light

### example 1: look at the clock under the lamp
1. go to dresser
2. take alarmclock (from the receptacle found at the current location)
3. go to desklamp
4. use desklamp

### example 2: take the bowl to the lamp
1. go to desk
2. take bowl (from the receptacle found at the current location)
3. go to desklamp
4. use desklamp

## pick_clean_then_place_in_recep

### example 1: Slice an apple or vegetable followed by rinsing it
1. go to diningtable
2. take knife (from the receptacle found at the current location)
3. go to apple
4. slice apple
5. go to diningtable
6. move knife to diningtable
7. go to diningtable
8. take apple (from the receptacle found at the current location)
9. go to sinkbasin
10. clean the carried object with apple
11. go to diningtable
12. move apple to diningtable

### example 2: wash the butter knife and put it back on the counter
1. go to countertop
2. take butterknife (from the receptacle found at the current location)
3. go to sinkbasin
4. clean the carried object with butterknife
5. go to countertop
6. move butterknife to countertop

## pick_cool_then_place_in_recep

### example 1: put a chilled apple on a kitchen counter
1. go to microwave
2. take apple (from the receptacle found at the current location)
3. go to fridge
4. cool the carried object with apple
5. go to countertop
6. move apple to countertop

### example 2: Place a cool apple in the white bin.
1. go to countertop
2. take apple (from the receptacle found at the current location)
3. go to fridge
4. cool the carried object with apple
5. go to garbagecan
6. move apple to garbagecan

## pick_heat_then_place_in_recep

### example 1: Put a heated apple on the table. 
1. go to diningtable
2. take apple (from the receptacle found at the current location)
3. go to microwave
4. heat the carried object with apple
5. go to diningtable
6. move apple to diningtable

### example 2: put heated apple in sink
1. go to fridge
2. take apple (from the receptacle found at the current location)
3. go to microwave
4. heat the carried object with apple
5. go to sinkbasin
6. move apple to sinkbasin

## pick_two_obj_and_place

### example 1: Move two alarm clocks from the desk to the night stand. 
1. go to desk
2. take alarmclock (from the receptacle found at the current location)
3. go to dresser
4. move alarmclock to dresser
5. go to desk
6. take alarmclock (from the receptacle found at the current location)
7. go to dresser
8. move alarmclock to dresser

### example 2: Put two books on a desk.
1. go to sidetable
2. take book (from the receptacle found at the current location)
3. go to desk
4. move book to desk
5. go to bed
6. take book (from the receptacle found at the current location)
7. go to desk
8. move book to desk
