# AI and numerical code with Sofozit

Sofozit's AI story is deliberately simple: native numeric loops with fixed-size vectors, no runtime, no dependencies. `libs/ai.sof` provides the building blocks, and you compile the whole program to a native executable.

## Importing the library

From a file in `examples/`:

```sofozit
use "../libs/ai.sof";
```

From a file in the project root, use `use "libs/ai.sof";`. Paths are relative to the importing file.

## Vector size

`libs/ai.sof` uses `[f64; 8]` as its vector type. To change it, edit the array sizes in that file and recompile. The type checker catches every mismatched size.

## Available functions

| Function | Description |
| --- | --- |
| `dot(a, b) -> f64` | Dot product |
| `add(a, b) -> [f64; 8]` | Element-wise sum |
| `scale(a, factor) -> [f64; 8]` | Multiply every element |
| `mean(a) -> f64` | Arithmetic mean |
| `sigmoid(x) -> f64` | `1 / (1 + exp(-x))` |
| `relu(x) -> f64` | Rectified linear unit |
| `mean_squared_error(predictions, targets) -> f64` | MSE |
| `predict(model, x) -> f64` | Evaluate a `LinearModel` |
| `train(inputs, targets, learning_rate, steps) -> LinearModel` | Batch gradient descent |

`LinearModel` is a struct with `weight` and `bias` fields.

## Training a model

```sofozit
use "../libs/ai.sof";

fn main() -> i32 {
    let inputs: [f64; 8] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0];
    let targets: [f64; 8] = [3.0, 5.0, 7.0, 9.0, 11.0, 13.0, 15.0, 17.0];
    let model: LinearModel = train(inputs, targets, 0.01, 2000);

    print("weight = ");
    println(model.weight);
    print("bias = ");
    println(model.bias);
    return 0;
}
```

Run it with `./sof examples/ai.sof`. It should learn `weight ≈ 2.0` and `bias ≈ 1.0`.

## Writing your own optimizers

The language has everything needed for plain numerical algorithms: arrays, loops, structs, and float math. For example, a manual gradient step:

```sofozit
fn train_once(inputs: [f64; 8], targets: [f64; 8], rate: f64, model: LinearModel) -> LinearModel {
    let mut next: LinearModel = model;
    let mut grad_weight: f64 = 0.0;
    let mut grad_bias: f64 = 0.0;
    for i in 0..len(inputs) {
        let error: f64 = predict(next, inputs[i]) - targets[i];
        grad_weight += error * inputs[i];
        grad_bias += error;
    }
    next.weight -= rate * grad_weight / 8.0;
    next.bias -= rate * grad_bias / 8.0;
    return next;
}
```

## Interoperating with Python

Sofozit does not embed Python yet. The practical pattern today is to use Sofozit for a hot numeric kernel, compile it to a native executable or object, and call it from a Python driver through your platform's FFI. Full Python embedding and tensor bindings are on the roadmap.
